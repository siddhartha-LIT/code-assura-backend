from typing import TypeAlias
from uuid import UUID, uuid4

EntityId: TypeAlias = UUID


def new_entity_id() -> EntityId:
    return uuid4()

