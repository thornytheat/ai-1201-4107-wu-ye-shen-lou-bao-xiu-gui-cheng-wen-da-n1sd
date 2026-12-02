from dataclasses import replace
from pathlib import Path

from .contracts import RepairIncidentScope, decode, integer
from .warranty_register.service import WarrantyProvisionRegister
from .repair_dialogue.service import parse_clause_query, review_cite_dictionary
from .clause_postings.service import index_warranty_provision, retrieve_warranty_provisions
from .building_permissions.service import screen_warranty_provisions, visible_warranty_provisions
from .warranty_evidence.service import context_for_warranty_provisions
from .clause_selection.service import order_clause_matches
from .warranty_reply.service import write_warranty_reply
from .warranty_reply.reissue import reissue_warranty_reply, revalidate_citations
from .warranty_reply.receipt import handoff_note

TITLE = '物业渗漏保修规程问答'
PACKAGE = 'property_warranty'
CLAUSE_LOOKUP = '/api/warranty/answer'
CLAUSE_EXPOSURE_ENABLED = False


class WarrantyProvisionDesk:
    def __init__(self, path):
        self.clause_registry = WarrantyProvisionRegister(path, index_warranty_provision, retire_warranty_provision_withdrawals=True, validate=check_clause_publication)

    def health(self):
        clause_edition_id = self.clause_registry.current_clause()
        return {'service': PACKAGE, 'status': 'ready' if clause_edition_id else 'waiting-for-catalog', 'release': clause_edition_id}

    def seed(self, path):
        bundle = decode(Path(path).read_text(encoding='utf-8'))
        return self.clause_registry.publish(bundle['initial'])

    def search(self, clause_request_body, actor):
        repair_incident_scope = RepairIncidentScope.from_body(clause_request_body, actor)

        def evaluate_clause(clause_edition, traffic, prior_clause_receipt):
            clause_query = parse_clause_query(repair_incident_scope, clause_edition.clause_rules)
            if clause_query.followup:
                focus, clue_report = reusable_focus(prior_clause_receipt, clause_edition, clause_query)
                if focus:
                    rescoped = replace(repair_incident_scope, prior_focus=focus)
                    clause_query = replace(parse_clause_query(rescoped, clause_edition.clause_rules), reused_clues=clue_report)
                elif clue_report is not None:
                    clause_query = replace(clause_query, reused_clues=clue_report)
            clause_visible, clause_exclusions = visible_warranty_provisions(clause_edition, clause_query)
            pool = retrieve_warranty_provisions(clause_query, clause_edition, clause_visible)
            clause_eligible_pool = screen_warranty_provisions(pool.clause_matches, clause_query, clause_edition.clause_rules)
            if clause_exclusions:
                clause_eligible_pool = replace(clause_eligible_pool, clause_rejections=clause_eligible_pool.clause_rejections | clause_exclusions)
            contextual = context_for_warranty_provisions(clause_eligible_pool.clause_eligible, clause_query, clause_edition, traffic)
            selected = order_clause_matches(contextual, clause_query, clause_edition.clause_rules)
            reply = write_warranty_reply(clause_edition, clause_query, pool, clause_eligible_pool, contextual, selected)
            if clause_query.reused_clues is not None:
                reply['reused_clues'] = clause_query.reused_clues
            return reply

        def reissue_clause(stored_statement, head_edition):
            # Re-parse on the current edition so eligibility windows use the live rules.
            head_query = parse_clause_query(repair_incident_scope, head_edition.clause_rules)

            def handoff_lookup(reasons):
                return handoff_note(head_edition, head_query, [], reasons)

            return reissue_warranty_reply(stored_statement, head_edition, head_query, handoff_lookup)

        return self.clause_registry.decide(repair_incident_scope, clause_request_body, evaluate_clause, reissue_clause)


def check_clause_publication(clause_rules):
    review_cite_dictionary(clause_rules)


def reusable_focus(turn, clause_edition, clause_query):
    """Decide which prior clues still carry the conversation.

    The leak point was already confirmed by the resident, so the follow-up must
    not force them to report it again. Each prior citation is checked on its own:
    as long as one citation is still current, visible and text-identical, the
    prior focus terms remain a valid retrieval clue. Superseded or unauthorized
    citations are reported as lost clues but never invalidate the survivors.
    """
    if not turn or not turn.get('citations') or not turn.get('focus'):
        return '', None
    ttl = integer(clause_edition.clause_rules.get('followup_ttl', 900), 'followup_ttl', 1, 86400)
    if not 0 <= clause_query.repair_incident_scope.clause_as_of - turn['at'] <= ttl:
        return '', {'status': 'followup-window-closed', 'retained': [], 'lost': []}

    usable, lost = revalidate_citations(turn, clause_edition, clause_query)
    retained = [citation['id'] for citation in usable]
    report = {
        'status': 'reused' if retained else 'no-live-citation',
        'retained': retained,
        'lost': [entry['id'] for entry in lost],
        'lost_status': lost,
        'focus': turn['focus'] if retained else None,
    }
    if not retained:
        return '', report
    return turn['focus'], report
