"""Small fake PPE model for transport/lifecycle tests, not detection accuracy."""
from types import SimpleNamespace
from common.schemas import IncrementOutput, Metric
from runtime.services import IncrementService, ServiceRegistry


class FakePPE:
    load_count = 1

    def create_session(self, settings):
        return SimpleNamespace(last_snapshot=None, last_snapshot_time=-1, seen=0, closed=False)

    def infer(self, frame, *, session, task_id, camera_id, frame_id, timestamp_ms, **kwargs):
        session.seen += 1
        return IncrementOutput(
            task_id=task_id, camera_id=camera_id, increment_id='increment_001_ppe',
            frame_id=frame_id, timestamp_ms=timestamp_ms, annotations=[],
            statistics=[Metric(key=key, name=key, value=0)
                        for key in ('person', 'no_hardhat', 'no_safety_vest')],
        )

    def finish_session(self, session, timestamp, reason):
        session.closed = True
        return {}


def ppe_registry():
    registry = ServiceRegistry()
    registry.register(IncrementService({'id': 'increment_001_ppe', 'version': 'test'}, FakePPE))
    return registry


def frame_packet(socket):
    """Consume task status notifications before the next visible frame."""
    for _ in range(30):
        packet = socket.receive_json()
        if packet['type'] == 'task':
            continue
        if packet['type'] != 'frame':
            raise AssertionError(f'Expected observed frame, got {packet}')
        return packet
    raise AssertionError('No frame received')


def completed_packet(socket):
    for _ in range(30):
        packet = socket.receive_json()
        if packet['type'] in {'task', 'frame'}:
            continue
        if packet['type'] != 'complete':
            raise AssertionError(f'Expected completion, got {packet}')
        return packet
    raise AssertionError('No completion received')
