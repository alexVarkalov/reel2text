"""Minimal Todoist API v1 client: list projects/sections/labels, create tasks."""

from __future__ import annotations

from typing import Any

import httpx

BASE = "https://api.todoist.com/api/v1"


class Todoist:
    def __init__(self, token: str) -> None:
        self._http = httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {token}"}, timeout=20)

    def _list(self, path: str, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor = None
        while True:
            r = self._http.get(path, params={**params, "limit": 200, **({"cursor": cursor} if cursor else {})})
            r.raise_for_status()
            data = r.json()
            items += data["results"]
            cursor = data.get("next_cursor")
            if not cursor:
                return items

    def destinations(self) -> list[dict[str, Any]]:
        """Flat list of places a task can go: every active project and each of its sections."""
        projects = [p for p in self._list("/projects") if not p.get("is_archived") and not p.get("is_deleted")]
        sections = [s for s in self._list("/sections") if not s.get("is_archived") and not s.get("is_deleted")]
        by_id = {p["id"]: p for p in projects}

        def path(p: dict[str, Any]) -> str:  # "Parent / Child" for nested projects
            parent = by_id.get(p.get("parent_id"))
            return f"{path(parent)} / {p['name']}" if parent else p["name"]

        out = []
        for p in sorted(projects, key=lambda p: (not p.get("inbox_project"), path(p).lower())):
            out.append({"label": path(p), "project_id": p["id"], "section_id": None})
            for s in sorted((s for s in sections if s["project_id"] == p["id"]), key=lambda s: s["section_order"]):
                out.append({"label": f"{path(p)} § {s['name']}", "project_id": p["id"], "section_id": s["id"]})
        return out

    def labels(self) -> list[str]:
        return [lab["name"] for lab in self._list("/labels")]

    def create_task(
        self,
        content: str,
        description: str,
        project_id: str | None,
        section_id: str | None,
        labels: list[str],
        due_string: str | None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"content": content, "description": description, "labels": labels}
        if project_id:
            body["project_id"] = project_id
        if section_id:
            body["section_id"] = section_id
        if due_string:
            body["due_string"] = due_string
        r = self._http.post("/tasks", json=body)
        r.raise_for_status()
        task = r.json()
        return {"id": task["id"], "content": task["content"], "url": f"https://app.todoist.com/app/task/{task['id']}"}
