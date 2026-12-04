from dataclasses import dataclass

from art.layout import ProofPage
from art.origin import page_identity
from exhibit import BusinessError, beat_number, fields, identifier
from screen.readiness import PreparationRef, ReadyClaim


@dataclass(frozen=True)
class TakeoverState:
    session: str
    page: ProofPage
    last_beat: int
    generation: int
    preparation: PreparationRef | None
    candidate_page: ProofPage | None
    claim: ReadyClaim | None

    def candidate_dict(self):
        if self.preparation is None:
            return None
        return {'preparation': self.preparation.as_dict(), 'page': self.candidate_page.as_dict()}

    def claim_dict(self):
        return self.claim.as_dict() if self.claim is not None else None


def parse_takeover(body):
    session, page, last_beat, generation, candidate, claim = fields(
        body, 'session', 'page', 'last_beat', 'generation', 'candidate', 'claim')
    session = identifier(session, 'session')
    page = ProofPage.from_dict(page)
    last_beat = beat_number(last_beat)
    generation = beat_number(generation)
    if candidate is None and claim is None:
        return TakeoverState(session, page, last_beat, generation, None, None, None)
    if not isinstance(candidate, dict) or not isinstance(claim, dict):
        raise BusinessError('invalid_takeover', 'A takeover candidate and claim must appear together')
    source, pixels = fields(candidate, 'preparation', 'page')
    preparation = PreparationRef.from_dict(source)
    candidate_page = ProofPage.from_dict(pixels)
    if page_identity(candidate_page.origin) != page_identity(preparation.origin):
        raise BusinessError('wrong_origin', 'The takeover candidate does not match its preparation', 409)
    ready = ReadyClaim.from_dict(claim)
    if ready.preparation != preparation or preparation.session != session or preparation.beat <= last_beat:
        raise BusinessError('invalid_takeover', 'The takeover claim does not fit the installed state')
    return TakeoverState(session, page, last_beat, generation, preparation, candidate_page, ready)
