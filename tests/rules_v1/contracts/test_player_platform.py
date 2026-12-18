"""P01. Only message shape is under test here, not live token authority."""
import unittest
from pathlib import Path

from referencing import Resource

from rules_v1.model.loader import build_registry, load_schema_docs, validate

ROOT = Path(__file__).resolve().parents[3] / 'packages/contracts/schema/rules-v1'
ADDRESS = dict(matchId='table', packageDigest='sha256:' + 'a' * 64)
SCREEN = dict(seatLabel='下一位', progress='1/4', handoffId='handoff-1')
BINDING = dict(snapshotId='state-1', revision=1, viewGeneration=1)
VIEW = dict(schemaVersion='player-view/1', matchId='table', **BINDING,
            observerRef=dict(matchId='table', kind='player', instanceId='east'),
            phase='input', visibleObjects=[], visibleRegions=[], availableInvocations=[],
            visibleRecords=[], publicReceipts=[], result=None)
PRIVATE = dict(phase='playing', view=VIEW, layout=None, actions=[])
NEUTRAL = dict(phase='handoff', screen=SCREEN)


def envelope(operation, **kwargs):
    return dict(version='player-platform/1', requestId='click-1', operation=operation, **kwargs)


class PlayerPlatformContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = load_schema_docs(ROOT)['player-platform-v1']
        cls.registry = build_registry(ROOT / 'player-view/1').with_resource(
            cls.schema['$id'], Resource.from_contents(cls.schema))

    def check(self, side, valid, message):
        errors = validate(message, self.schema, '#/$defs/' + side, self.registry)
        self.assertEqual(not errors, valid, errors or message)

    def test_five_requests_and_immutable_input_identity(self):
        submit = envelope('submit', **ADDRESS, seatToken='seat', actionId='pick',
                          arguments={'target': 'candidate-1'}, windowId='first', **BINDING)
        for message in (envelope('create', packageBase64='e30='),
                        envelope('handoff', **ADDRESS, recoveryToken='recover'),
                        envelope('take', **ADDRESS, takeToken='confirm'),
                        envelope('view', **ADDRESS, seatToken='seat'), submit):
            self.check('request', True, message)
            self.check('request', False, dict(message, playerId='east'))
            self.check('request', False, dict(message, version='local-player-handoff-v1.1'))
        for key in ('requestId', 'packageDigest'):
            self.check('request', False, {**submit, key: submit[key] + '\n'})
        for key in ('requestId', 'packageDigest', 'matchId', 'seatToken', 'windowId', *BINDING):
            self.check('request', False, {k: v for k, v in submit.items() if k != key})
        for operation in ('take', 'view', 'submit'):
            self.check('request', False, envelope(operation, **ADDRESS, recoveryToken='recover'))

    def test_public_private_and_error_envelopes(self):
        def success(op, **values):
            return envelope(op, ok=True, game=ADDRESS, **values)
        screen = success('handoff', **NEUTRAL)
        switch = success('submit', **NEUTRAL, takeToken='next', receiptId='receipt')
        start = success('create', **NEUTRAL, takeToken='first', recoveryToken='recover')
        error = envelope('create', ok=False, error=dict(code='INVALID_ENTRY',
                         path='/initialSetup/flowStart', message='缺少开局流程'))
        for reply in (start, screen, switch, error,
                      success('take', **PRIVATE, seatToken='seat'),
                      success('view', **PRIVATE),
                      success('submit', **PRIVATE, receiptId='receipt')):
            self.check('reply', True, reply)
        for reply in (start, screen, switch, error):
            self.check('reply', False, dict(reply, view=VIEW))
            self.check('reply', False, dict(reply, seatToken='seat'))
        self.check('reply', False, dict(screen, takeToken='confirm'))
        self.check('reply', False, dict(screen, screen=dict(SCREEN, hand=['hidden'])))
        self.check('reply', False, dict(success('view', **PRIVATE), view=dict(VIEW, hand=[])))
