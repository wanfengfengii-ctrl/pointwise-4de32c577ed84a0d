from art.layout import ProofPage
from exhibit import fields, identifier, query_beat
from screen.output import consume_pulse, read_local_actual
from screen.readiness import ReadyClaim, claim_candidate
from screen.staging import stage_page
from screen.takeover import parse_takeover
from show.pulses import PublicPulse


def handle_stage(body, proofs, programs, pages):
    session, beat, side, origin = fields(body, 'session', 'beat', 'side', 'origin')
    return stage_page(proofs, programs, pages, session, beat, side, origin).as_dict()


def accept_local_claim(body, pages):
    result = claim_candidate(pages, ReadyClaim.from_dict(body))
    return {'claim': result.as_dict() if result is not None else None}


def build_actual_report(actual, screen_id=None):
    report = {'session': actual.session, 'beat': actual.beat, 'side': actual.page.origin.side,
            'origin': actual.page.origin.as_dict()}
    if screen_id is not None:
        report['screen'] = screen_id
    return report


def _actual_response(actual, screen_id=None):
    return {'actual': actual.as_dict(), 'report': build_actual_report(actual, screen_id)}


def accept_public_pulse(body, pages, screen_id=None):
    return _actual_response(consume_pulse(pages, PublicPulse.from_dict(body)), screen_id)


def handle_local_actual(query, pages, screen_id=None):
    session, beat = fields(query, 'session', 'beat')
    actual = read_local_actual(pages, identifier(session, 'session'), query_beat(beat))
    return _actual_response(actual, screen_id)


def handle_opening_install(body, pages):
    session, page = fields(body, 'session', 'page')
    pages.install_opening(identifier(session, 'session'), ProofPage.from_dict(page))
    return {'session': session, 'side': pages.side, 'status': 'initialized'}


def handle_takeover_install(body, pages):
    takeover = parse_takeover(body)
    pages.install_takeover(takeover)
    return {'session': takeover.session, 'side': pages.side, 'status': 'installed'}
