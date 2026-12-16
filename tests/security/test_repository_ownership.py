from uuid import uuid4

import pytest
from src.memory.task_store import InMemoryTaskRepository
from src.schemas.tasks import TaskStatus


@pytest.mark.asyncio
async def test_memory_task_repository_enforces_owner_on_read_and_update() -> None:
    repository = InMemoryTaskRepository()
    owner_id = uuid4()
    other_user_id = uuid4()
    task, _ = await repository.create_task(
        owner_user_id=owner_id,
        owner_role="risk_analyst",
        query="Investigate a synthetic anomaly.",
    )

    assert await repository.get_task(task.task_id, actor_user_id=owner_id) == task
    assert await repository.get_task(task.task_id, actor_user_id=other_user_id) is None
    assert (
        await repository.update_task(
            task.task_id,
            actor_user_id=other_user_id,
            status=TaskStatus.CANCELLED,
        )
        is None
    )

    unchanged = await repository.get_task(task.task_id, actor_user_id=owner_id)
    assert unchanged is not None
    assert unchanged.status == TaskStatus.QUEUED

    admin_update = await repository.update_task(
        task.task_id,
        actor_user_id=other_user_id,
        is_admin=True,
        status=TaskStatus.CANCELLED,
    )
    assert admin_update is not None
    assert admin_update.status == TaskStatus.CANCELLED
