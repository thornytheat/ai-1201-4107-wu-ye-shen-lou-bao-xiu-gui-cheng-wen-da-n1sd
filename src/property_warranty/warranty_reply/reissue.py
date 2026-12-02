"""Re-issue a frozen formal answer after a transport retry.

The formal answer (its receipt, release and text) is immutable. A later
publication must not silently rewrite it, but a retry also must not hand back
evidence that has since been superseded or whose building authorization was
withdrawn. Each stored citation is therefore re-validated independently against
the current edition; the survivors rebuild the answer and the withdrawn ones
are recorded for audit instead of being returned.
"""

from ..building_permissions.conditions import can_read, has_grant
from .contracts import FALLBACK, READY, SUBJECT_FIELD

STATUS_BY_REASON = {
    'superseded': 'clause-superseded',
    'withdrawn': 'clause-withdrawn',
    'unauthorized': 'building-authorization-withdrawn',
    'ineligible': 'clause-no-longer-eligible',
    'corrupted': 'citation-text-changed',
}


def _citation_status(citation, head_edition, query):
    record = head_edition.authority.get(citation['id'])
    if record is None:
        return 'withdrawn'
    # Authorization is checked first: even a re-published row must not travel
    # with a retry once the building's read grant has been taken back.
    if not has_grant(record, query.repair_incident_scope.actor):
        return 'unauthorized'
    if record.get('_revision') != citation['row_version']:
        # The leak point itself stays confirmed; only this provision was re-issued.
        return 'superseded'
    start, end = citation['span']
    current_text = record.get('text')
    if not isinstance(current_text, str) or current_text[start:end] != citation['quote']:
        return 'corrupted'
    if not can_read(record, head_edition.authority, query, head_edition.live_settings):
        # Still visible to the reader, but the row no longer meets eligibility windows.
        return 'ineligible'
    return None


def revalidate_citations(statement, head_edition, query):
    """Split stored citations into still-usable clues and lost ones."""
    usable, lost = [], []
    for citation in statement.get('citations', []):
        reason = _citation_status(citation, head_edition, query)
        if reason is None:
            usable.append(citation)
        else:
            lost.append({'id': citation['id'], 'row_version': citation['row_version'],
                         'status': STATUS_BY_REASON[reason], 'reason': reason})
    return usable, lost


def reissue_warranty_reply(statement, head_edition, query, handoff_lookup=None):
    """Project a stored answer onto the current edition for a retry.

    Returns a new response object. The original `receipt` is preserved so the
    resident sees one formal answer; a `reissue` block documents the current
    head and every citation that could no longer travel with the retry.
    """
    usable, lost = revalidate_citations(statement, head_edition, query)
    usable_ids = {citation['id'] for citation in usable}

    # Copy items: the stored statement must stay byte-stable for future replays.
    items = [dict(item) for item in statement.get('items', []) if item[SUBJECT_FIELD] in usable_ids]
    for position, item in enumerate(items, start=1):
        item['citation_number'] = position

    projected = dict(statement)
    projected['items'] = items
    projected['citations'] = [item['citation'] for item in items]
    projected['answer'] = '\n'.join(f"[{item['citation_number']}] {item['citation']['quote']}" for item in items) or None
    projected['state'] = READY if items else FALLBACK

    reasons = dict(statement.get('reasons', {}))
    for entry in lost:
        reasons[entry['status']] = reasons.get(entry['status'], 0) + 1
    projected['reasons'] = dict(sorted(reasons.items()))
    projected['live_release'] = head_edition.clause_head_version

    handoff = None
    if not items:
        if handoff_lookup is not None:
            handoff = handoff_lookup(projected['reasons'])
        if handoff is None:
            handoff = statement.get('handoff')
        if handoff is not None:
            projected['handoff'] = handoff

    projected['reissue'] = {
        'receipt': statement.get('receipt'),
        'original_release': statement.get('release'),
        'live_release': head_edition.clause_head_version,
        'retained_citations': len(usable),
        'withdrawn_citations': lost,
        'handoff': handoff is not None,
    }
    # The receipt is the identity of the single formal answer; it never changes.
    projected['receipt'] = statement.get('receipt')
    return projected
