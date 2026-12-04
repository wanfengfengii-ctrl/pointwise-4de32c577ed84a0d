from art.origin import page_identity
from exhibit import BusinessError
from review.inbox import ReportedActual
from review.reconcile import reconcile_actuals
from session.queries import require_program_beat


def receive_actual(body, programs, proofs, inbox, replacements=None):
    actual = ReportedActual.from_dict(body)
    require_program_beat(programs, actual.session, actual.beat)
    if actual.side != actual.origin.side:
        raise BusinessError('wrong_screen', 'The origin belongs to a different side', 409)
    page = proofs.read_page(actual.origin.proof, actual.side)
    if page_identity(page.origin) != page_identity(actual.origin):
        raise BusinessError('wrong_origin', 'The report does not match the frozen page', 409)
    if replacements is not None and actual.screen != replacements.owner_for(actual.session, actual.side, actual.beat):
        raise BusinessError('wrong_instance', 'This beat belongs to another screen instance', 409)
    status = inbox.accept(actual)
    actuals = inbox.read_sides(actual.session, actual.beat)
    return status, reconcile_actuals(actual.session, actual.beat, actuals)
