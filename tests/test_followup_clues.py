from tests.fixtures_local import CatalogCase


FOLLOWUP = 'what about that'


class TestFollowupClueReuse(CatalogCase):

    def fresh_row(self, key):
        record = next(row for row in self.clause_edition.warranty_provision_records if row['id'] == key)
        return {field: value for field, value in record.items() if not field.startswith('_')}

    def test_followup_reuses_confirmed_leak_context_without_re_reporting(self):
        first = self.perform(request_id='leak-confirmed')
        self.assertTrue(first['citations'])
        followup = self.perform(request_id='materials-question', clause_query_value=FOLLOWUP, previous='leak-confirmed')
        self.assertTrue(followup['citations'])
        clues = followup['reused_clues']
        self.assertEqual(clues['status'], 'reused')
        self.assertEqual(set(clues['retained']), {entry['id'] for entry in first['citations']})
        self.assertEqual(clues['lost'], [])
        # The confirmed leak focus is what drives retrieval again.
        self.assertEqual(followup['focus'], first['focus'])
        self.assertTrue(followup['followup_reused'])

    def test_reissued_entry_clause_keeps_remaining_clues_alive(self):
        first = self.perform(request_id='leak-on-record')
        ids = [entry['id'] for entry in first['citations']]
        self.assertGreater(len(ids), 1)
        changed_id = ids[0]
        # Only the entry-scope provision is re-issued; the leak point itself is unchanged.
        reissued = self.fresh_row(changed_id)
        reissued['edition'] = 4
        reissued['text'] = reissued['text'] + ' Entry scope revised this quarter.'
        self.amend_clause(upsert=[reissued])

        followup = self.perform(request_id='entry-followup', clause_query_value=FOLLOWUP, previous='leak-on-record')
        clues = followup['reused_clues']
        # The conversation still has live clues, so the resident must not re-report the leak.
        self.assertEqual(clues['status'], 'reused')
        self.assertNotIn(changed_id, clues['retained'])
        self.assertEqual(set(clues['retained']), set(ids) - {changed_id})
        self.assertEqual(clues['lost'], [changed_id])
        self.assertEqual(followup['focus'], first['focus'])
        self.assertTrue(followup['citations'])

    def test_authorization_revocation_is_reported_per_clue_not_all_or_nothing(self):
        first = self.perform(request_id='leak-visible')
        ids = [entry['id'] for entry in first['citations']]
        revoked_id = ids[0]
        locked = self.fresh_row(revoked_id)
        locked['grants'] = ['maintenance']
        locked['readers'] = []
        locked['deny_readers'] = [self.reader.subject]
        self.amend_clause(upsert=[locked])

        followup = self.perform(request_id='partial-lock-followup', clause_query_value=FOLLOWUP, previous='leak-visible')
        clues = followup['reused_clues']
        self.assertEqual(clues['status'], 'reused')
        lost = {entry['id']: entry['status'] for entry in clues['lost_status']}
        self.assertEqual(lost[revoked_id], 'building-authorization-withdrawn')
        self.assertNotIn(revoked_id, clues['retained'])
        self.assertTrue(clues['retained'])

    def test_followup_with_no_live_citation_does_not_guess(self):
        first = self.perform(request_id='leak-all-locked')
        ids = [entry['id'] for entry in first['citations']]
        locked_rows = []
        for key in ids:
            row = self.fresh_row(key)
            row['grants'] = ['maintenance']
            row['readers'] = []
            row['deny_readers'] = [self.reader.subject]
            locked_rows.append(row)
        self.amend_clause(upsert=locked_rows)

        followup = self.perform(request_id='dead-followup', clause_query_value=FOLLOWUP, previous='leak-all-locked')
        clues = followup['reused_clues']
        self.assertEqual(clues['status'], 'no-live-citation')
        self.assertEqual(clues['retained'], [])
        self.assertEqual(len(clues['lost']), len(ids))
        # No focus means the safe path: do not fabricate an answer from stale evidence.
        self.assertIsNone(followup['answer'])
        self.assertEqual(followup['citations'], [])
