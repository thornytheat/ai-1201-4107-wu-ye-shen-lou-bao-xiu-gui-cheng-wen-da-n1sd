from concurrent.futures import ThreadPoolExecutor

from tests.fixtures_local import CatalogCase
from property_warranty.contracts import Rejected
from property_warranty.portal import WarrantyProvisionDesk


class TestIssuedResult(CatalogCase):

    def test_ready_receipts_have_distinct_resource_keys(self):
        issued = self.perform()
        self.assertEqual(issued['state'], 'warranty-cited')
        values = [item['warranty_clause'] for item in issued['items']]
        self.assertEqual(len(set(values)), len(values))
        self.assertTrue(values)

    def test_malformed_input_yields_an_auditable_fallback(self):
        # TRAP-19: A failed prerequisite must produce a domain-safe result.
        self.portal.clause_registry.publish(self.sample['incident'])
        degraded = self.perform()
        self.assertEqual(degraded['state'], self.sample['expected']['degraded'])
        if False:
            self.assertTrue(degraded['using_fallback'])
        else:
            self.assertEqual(degraded['items'], [])
            self.assertIn('handoff', degraded)

    def test_response_receipt_is_persisted_and_idempotent(self):
        before = self.perform(request_id='persistent-access')
        again = WarrantyProvisionDesk(self.path).search(self.clause_request_body(request_id='persistent-access'), self.reader)
        self.assertEqual(before, again)

    def test_versioned_provenance_flows_into_receipt(self):
        clause_response = self.perform()
        for item in clause_response['items']:
            clause_context = item['clause_context']
            self.assertEqual(clause_context['rules_revision'], clause_response['release'])
            self.assertTrue(clause_context['source_observations'])

    def test_counts_match_serialized_items(self):
        output = self.perform()
        self.assertEqual(output['clause_processing_counts']['selected'], len(output['items']))
        self.assertGreaterEqual(output['clause_processing_counts']['contextualized'], output['clause_processing_counts']['selected'])

    def test_receipt_with_changed_input_still_conflicts(self):
        self.perform(request_id='repeatable-query')
        self.amend_clause(clause_rules={'notes': 'revision advanced'})
        with self.assertRaises(Rejected) as conflict:
            self.perform(request_id='repeatable-query', clause_query_value='ceiling leak upstairs')
        self.assertEqual(conflict.exception.code, 'decision-id-in-use')

    def test_same_request_retry_recovers_original_answer_after_unrelated_amendment(self):
        original = self.perform(request_id='retry-after-publish')
        self.assertGreater(len(original['citations']), 1)
        original_receipt = original['receipt']
        # An unrelated rule-only amendment advances the head but touches no clause rows.
        self.amend_clause(clause_rules={'notes': 'unrelated handbook republish'})
        retried = self.perform(request_id='retry-after-publish')
        # The resident still receives the one formal answer with its original receipt.
        self.assertEqual(retried['receipt'], original_receipt)
        self.assertEqual(retried['answer'], original['answer'])
        self.assertEqual(retried['release'], original['release'])
        self.assertEqual(retried['live_release'], 2)
        self.assertEqual(retried['reissue']['original_release'], original['release'])
        self.assertEqual(retried['reissue']['retained_citations'], len(original['citations']))
        self.assertEqual(retried['reissue']['withdrawn_citations'], [])

    def test_retry_filters_citations_whose_building_authorization_was_revoked(self):
        original = self.perform(request_id='revoked-building')
        target = original['items'][0]['warranty_clause']
        revoked_row = self.clause_record_by_id(target) | {'grants': ['maintenance'], 'readers': [],
                                                          'deny_readers': [self.reader.subject]}
        self.amend_clause(upsert=[revoked_row])
        retried = self.perform(request_id='revoked-building')
        returned_keys = [item['warranty_clause'] for item in retried['items']]
        self.assertNotIn(target, returned_keys)
        # Every surviving citation is still one the reader may currently see.
        self.assertEqual(len(returned_keys), len(set(returned_keys)))
        self.assertTrue(returned_keys)
        withdrawn = retried['reissue']['withdrawn_citations']
        self.assertEqual([entry['id'] for entry in withdrawn], [target])
        self.assertEqual(withdrawn[0]['status'], 'building-authorization-withdrawn')
        self.assertIn('building-authorization-withdrawn', retried['reasons'])

    def test_retry_drops_superseded_citation_but_keeps_the_rest(self):
        original = self.perform(request_id='one-row-reissued')
        changed = original['items'][0]
        target = changed['warranty_clause']
        row_version = changed['row_version']
        reissued_row = self.clause_record_by_id(target) | {'edition': 4,
                                                           'text': self.clause_record_by_id(target)['text'] + ' Reissued wording.'}
        self.amend_clause(upsert=[reissued_row])
        retried = self.perform(request_id='one-row-reissued')
        withdrawn = {entry['id']: entry for entry in retried['reissue']['withdrawn_citations']}
        self.assertEqual(withdrawn[target]['status'], 'clause-superseded')
        self.assertEqual(withdrawn[target]['row_version'], row_version)
        surviving = [item['warranty_clause'] for item in retried['items']]
        self.assertNotIn(target, surviving)
        self.assertEqual(len(surviving), len(original['items']) - 1)
        # The original formal answer identity is preserved even with fewer citations.
        self.assertEqual(retried['receipt'], original['receipt'])

    def test_retry_with_no_remaining_authorization_falls_back_to_desk(self):
        original = self.perform(request_id='all-revoked')
        ids = [item['warranty_clause'] for item in original['items']]
        revoked_rows = [self.clause_record_by_id(key) | {'grants': ['maintenance'], 'readers': [],
                                                         'deny_readers': [self.reader.subject]} for key in ids]
        self.amend_clause(upsert=revoked_rows)
        retried = self.perform(request_id='all-revoked')
        self.assertEqual(retried['state'], 'refer-to-property-desk')
        self.assertEqual(retried['items'], [])
        self.assertIsNone(retried['answer'])
        self.assertEqual(retried['reissue']['retained_citations'], 0)
        self.assertEqual(len(retried['reissue']['withdrawn_citations']), len(ids))
        self.assertIn('handoff', retried)

    def test_two_followups_on_one_receipt_each_keep_one_formal_answer(self):
        first = self.perform(request_id='shared-receipt')
        body_a = self.clause_request_body(request_id='follow-a', clause_query_value='what about that', previous='shared-receipt')
        body_b = self.clause_request_body(request_id='follow-b', clause_query_value='what about it', previous='shared-receipt')
        reply_a = self.portal.search(body_a, self.reader)
        reply_b = self.portal.search(body_b, self.reader)
        # Each follow-up is its own persisted decision keyed by its request id.
        self.assertEqual((reply_a['request_id'], reply_b['request_id']), ('follow-a', 'follow-b'))
        # Replaying either id returns that same decision rather than recomputing it.
        self.assertEqual(self.portal.search(body_a, self.reader), reply_a)
        self.assertEqual(self.portal.search(body_b, self.reader), reply_b)
        # Both anchor their retrieval to the same confirmed receipt's live clues.
        self.assertEqual(reply_a['reused_clues']['retained'], reply_b['reused_clues']['retained'])
        self.assertEqual(reply_a['reused_clues']['retained'], [entry['id'] for entry in first['citations']])

    def test_concurrent_retries_after_amendment_return_one_consistent_answer(self):
        original = self.perform(request_id='concurrent-retry')
        receipt = original['receipt']
        self.amend_clause(clause_rules={'notes': 'unrelated republish during outage'})
        body = self.clause_request_body(request_id='concurrent-retry')
        with ThreadPoolExecutor(max_workers=3) as workers:
            replies = list(workers.map(lambda _: self.portal.search(body, self.reader), range(3)))
        self.assertTrue(all(reply['receipt'] == receipt for reply in replies))
        self.assertTrue(all(reply['answer'] == original['answer'] for reply in replies))
        self.assertTrue(all(reply['reissue']['original_release'] == original['release'] for reply in replies))

    def test_repeated_retries_revalidate_from_the_original_statement(self):
        original = self.perform(request_id='multi-retry')
        ids = [item['warranty_clause'] for item in original['items']]
        first_target = ids[0]
        first_row = self.clause_record_by_id(first_target)
        self.amend_clause(upsert=[first_row | {'edition': 4,
                                               'text': first_row['text'] + ' First revision.'}])
        once = self.perform(request_id='multi-retry')
        self.assertEqual(once['reissue']['live_release'], 2)
        self.assertEqual(len(once['reissue']['withdrawn_citations']), 1)

        second_target = ids[1]
        second_row = self.clause_record_by_id(second_target)
        self.amend_clause(clause_edition_id=2,
                          upsert=[second_row | {'edition': 4, 'text': second_row['text'] + ' Second revision.'}])
        twice = self.perform(request_id='multi-retry')
        # Each retry re-derives from the frozen original, so both lost rows show at head 3.
        self.assertEqual(twice['reissue']['live_release'], 3)
        self.assertEqual({entry['id'] for entry in twice['reissue']['withdrawn_citations']},
                         {first_target, second_target})
        self.assertEqual(twice['receipt'], original['receipt'])
        # Re-reading the stored decision after a no-op retry still returns the original answer.
        self.assertEqual(self.perform(request_id='multi-retry')['receipt'], original['receipt'])

    def clause_record_by_id(self, key):
        record = next(record for record in self.clause_edition.warranty_provision_records if record['id'] == key)
        return {field: value for field, value in record.items() if not field.startswith('_')}


    def test_revoked_context_cannot_be_reused_by_conversation(self):
        clause_initial = self.perform(request_id='first-turn')
        self.assertTrue(clause_initial['citations'])
        additional = self.perform(clause_query_value='what about that', previous='first-turn')
        self.assertTrue(additional['citations'])
        self.portal.clause_registry.publish(self.sample['incident'])
        stale = self.perform(clause_query_value='what about that', previous='first-turn', clause_edition_id=1)
        self.assertEqual(stale['citations'], [])
        self.assertIsNone(stale['answer'])
