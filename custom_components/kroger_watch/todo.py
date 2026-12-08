"""To-do lists: the watchlist you edit, and the auto 'frequently bought' list."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KrogerCoordinator, find_product_id
from .entity import KrogerEntity

if TYPE_CHECKING:
    from . import KrogerConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KrogerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the two lists."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities([KrogerWatchlist(coordinator), KrogerFrequentList(coordinator)])


def _price_line(coordinator: KrogerCoordinator, product_id: str | None) -> str | None:
    product = (coordinator.data or {}).get(product_id or "")
    if product is None:
        return None
    parts = []
    if product.on_sale:
        parts.append(f"ON SALE ${product.promo_price:.2f} (reg ${product.regular_price:.2f})")
    elif product.regular_price is not None:
        parts.append(f"${product.regular_price:.2f}")
    else:
        parts.append("No price at this store")
    parts.append("delivery OK" if product.available_for_delivery else "not available for delivery")
    return ", ".join(parts)


class KrogerWatchlist(KrogerEntity, TodoListEntity):
    """Items you always want watched. Check an item off to pause it."""

    _attr_name = "Watchlist"
    _attr_icon = "mdi:cart-heart"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: KrogerCoordinator) -> None:
        super().__init__(coordinator, "watchlist")

    @property
    def _items(self) -> list[dict[str, Any]]:
        return self.coordinator.storage.watchlist

    def _describe(self, item: dict[str, Any]) -> str:
        if item.get("status") == "completed":
            return "Paused. Uncheck to watch again."
        if not item.get("product_id"):
            if item.get("no_match"):
                return (
                    "No match yet. Try a more specific name, or paste a 13-digit "
                    "Kroger product ID here."
                )
            return "Matching..."
        lines = [f"Matched: {item.get('matched_name') or item['product_id']}"]
        if price := _price_line(self.coordinator, item["product_id"]):
            lines.append(price)
        lines.append(f"ID: {item['product_id']}")
        return "\n".join(lines)

    @property
    def todo_items(self) -> list[TodoItem]:
        return [
            TodoItem(
                uid=item["uid"],
                summary=item["summary"],
                status=TodoItemStatus(item.get("status", "needs_action")),
                description=self._describe(item),
            )
            for item in self._items
        ]

    async def _async_changed(self) -> None:
        self.coordinator.storage.async_schedule_save()
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    async def async_create_todo_item(self, item: TodoItem) -> None:
        summary = (item.summary or "").strip()
        new: dict[str, Any] = {
            "uid": uuid4().hex,
            "summary": summary,
            "status": "needs_action",
            "product_id": None,
            "matched_name": None,
            "matched_for": None,
        }
        if explicit := find_product_id(item.description) or find_product_id(summary):
            new.update(product_id=explicit, matched_for=summary)
        self._items.append(new)
        await self._async_changed()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        stored = next((i for i in self._items if i["uid"] == item.uid), None)
        if stored is None:
            return
        old_description = self._describe(stored)

        if item.summary is not None and item.summary.strip() != stored["summary"]:
            stored["summary"] = item.summary.strip()
            stored.update(product_id=None, matched_name=None, matched_for=None, no_match=False)
        elif item.description is not None and item.description != old_description:
            # You edited the description: a product ID there picks the exact product.
            if explicit := find_product_id(item.description):
                stored.update(
                    product_id=explicit, matched_name=None, matched_for=stored["summary"]
                )

        if item.status is not None:
            stored["status"] = (
                "completed" if item.status == TodoItemStatus.COMPLETED else "needs_action"
            )
        await self._async_changed()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        self.coordinator.storage.watchlist = [
            i for i in self._items if i["uid"] not in set(uids)
        ]
        await self._async_changed()


class KrogerFrequentList(KrogerEntity, TodoListEntity):
    """Your most-bought items, rebuilt monthly. Delete one to stop watching it."""

    _attr_name = "Frequently bought"
    _attr_icon = "mdi:cart-arrow-down"
    _attr_supported_features = TodoListEntityFeature.DELETE_TODO_ITEM

    def __init__(self, coordinator: KrogerCoordinator) -> None:
        super().__init__(coordinator, "frequent")

    @property
    def todo_items(self) -> list[TodoItem]:
        storage = self.coordinator.storage
        items = []
        for entry in storage.frequent:
            if entry["product_id"] in storage.excluded:
                continue
            lines = [f"Bought {entry['count']}x recently"]
            if price := _price_line(self.coordinator, entry["product_id"]):
                lines.append(price)
            lines.append(f"ID: {entry['product_id']}")
            items.append(
                TodoItem(
                    uid=entry["product_id"],
                    summary=entry["name"],
                    status=TodoItemStatus.NEEDS_ACTION,
                    description="\n".join(lines),
                )
            )
        return items

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        storage = self.coordinator.storage
        for uid in uids:
            if uid not in storage.excluded:
                storage.excluded.append(uid)
        storage.async_schedule_save()
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()
