from exhibit import BusinessError, Database, beat_number, fields, identifier, screen_side
from review.reconcile import reconcile_actuals

PENDING_INSTALL = 'pending_install'
ACTIVE = 'active'


class ReplacementRegistry:
    def __init__(self, path):
        self.db = Database(path)
        self.db.initialize('''
            CREATE TABLE IF NOT EXISTS replacements (
                request TEXT PRIMARY KEY,
                session TEXT NOT NULL,
                side TEXT NOT NULL,
                anchor INTEGER NOT NULL,
                screen TEXT NOT NULL,
                first_beat INTEGER NOT NULL,
                status TEXT NOT NULL
            );
        ''')

    @staticmethod
    def _record(row):
        return {'request': row['request'], 'session': row['session'], 'side': row['side'],
                'anchor': row['anchor'], 'screen': row['screen'],
                'first_beat': row['first_beat'], 'status': row['status']}

    def find(self, request):
        with self.db.read() as connection:
            row = connection.execute('SELECT * FROM replacements WHERE request=?', (request,)).fetchone()
        return self._record(row) if row is not None else None

    def read(self, request):
        record = self.find(request)
        if record is None:
            raise BusinessError('unknown_replacement', 'Unknown replacement request', 404)
        return record

    def for_session(self, session):
        with self.db.read() as connection:
            row = connection.execute('SELECT * FROM replacements WHERE session=?', (session,)).fetchone()
        return self._record(row) if row is not None else None

    def register(self, request, session, side, anchor, screen, first_beat):
        with self.db.write() as connection:
            row = connection.execute('SELECT * FROM replacements WHERE request=?', (request,)).fetchone()
            if row is not None:
                record = self._record(row)
                same = (record['session'], record['side'], record['anchor'], record['screen'])
                if same != (session, side, anchor, screen):
                    raise BusinessError('request_conflict', 'The request ID already has other parameters', 409)
                return record
            taken = connection.execute('SELECT 1 FROM replacements WHERE session=?', (session,)).fetchone()
            if taken is not None:
                raise BusinessError('session_already_swapped',
                                    'The session already has a screen replacement', 409)
            connection.execute('INSERT INTO replacements VALUES (?, ?, ?, ?, ?, ?, ?)',
                               (request, session, side, anchor, screen, first_beat, PENDING_INSTALL))
            return {'request': request, 'session': session, 'side': side, 'anchor': anchor,
                    'screen': screen, 'first_beat': first_beat, 'status': PENDING_INSTALL}

    def mark_active(self, request):
        with self.db.write() as connection:
            connection.execute('UPDATE replacements SET status=? WHERE request=?',
                               (ACTIVE, request))

    def install_pending(self, session):
        record = self.for_session(session)
        return record is not None and record['status'] == PENDING_INSTALL

    def owner_for(self, session, side, beat):
        record = self.for_session(session)
        if record is not None and record['side'] == side and beat >= record['first_beat']:
            return record['screen']
        return None


def parse_replacement_request(body):
    request, session, side, anchor, screen = fields(body, 'request', 'session', 'side', 'anchor', 'screen')
    return (identifier(request, 'request'), identifier(session, 'session'), screen_side(side),
            beat_number(anchor), identifier(screen, 'screen'))


def build_takeover(record, proofs, ledger, inbox):
    session, side, anchor = record['session'], record['side'], record['anchor']
    origin = inbox.read_sides(session, anchor)[side].origin
    page = proofs.read_page(origin.proof, side)
    decision = ledger.read_unissued_decision(session, anchor)
    candidate = claim = None
    if decision is not None:
        claim = decision['claims'][side]
        source = claim['preparation']['origin']
        candidate = {'preparation': claim['preparation'],
                     'page': proofs.read_page(source['proof'], side).as_dict()}
    return {'session': session, 'page': page.as_dict(), 'last_beat': anchor,
            'generation': ledger.latest_generation(session, side),
            'candidate': candidate, 'claim': claim}


def register_replacement(body, programs, proofs, ledger, inbox, registry, spares, install):
    request, session, side, anchor, screen = parse_replacement_request(body)
    record = registry.find(request)
    if record is not None:
        same = (record['session'], record['side'], record['anchor'], record['screen'])
        if same != (session, side, anchor, screen):
            raise BusinessError('request_conflict', 'The request ID already has other parameters', 409)
    else:
        program = programs.read_program(session)
        if ledger.latest_published_beat(session) != anchor:
            raise BusinessError('anchor_not_latest',
                                'The anchor must be the latest published beat', 409)
        review = reconcile_actuals(session, anchor, inbox.read_sides(session, anchor))
        if review.status != 'reconciled':
            raise BusinessError('anchor_not_reconciled',
                                'The anchor beat is not reconciled on both screens', 409)
        position = program['beats'].index(anchor)
        if position + 1 >= len(program['beats']):
            raise BusinessError('no_continuation_beat',
                                'The schedule has no beat after the anchor', 409)
        if screen not in spares:
            raise BusinessError('spare_not_configured', 'The spare screen is not configured', 409)
        record = registry.register(request, session, side, anchor, screen,
                                   program['beats'][position + 1])
    if record['status'] != ACTIVE:
        try:
            install(record['screen'], build_takeover(record, proofs, ledger, inbox))
        except BusinessError as error:
            if error.status != 503:
                raise
        else:
            registry.mark_active(request)
            record = registry.read(request)
    return record
