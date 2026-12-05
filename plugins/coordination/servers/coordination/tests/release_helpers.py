"""A release for tests that are not about the review gate (#144): `release_hold` has no ungated form, so these give
it the gate of a one-page task read as it stands (it matches the history now, and needs no page view)."""

from __future__ import annotations

from a2a.types import a2a_pb2 as pb

from coordination.service import ReleaseGate


async def release_for_test(service, task_id: str, actor: str) -> pb.Task:
    stored = await service._store.get(task_id)
    history = len(stored.task.history) if stored is not None else 0
    return await service.release_hold(task_id, actor=actor, gate=ReleaseGate(history_len=history, total_pages=1))
