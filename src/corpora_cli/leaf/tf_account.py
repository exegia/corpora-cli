"""Authenticated Corpora version and view storage for Leaf."""

import json
import os
import re
from urllib.parse import urlsplit
from uuid import UUID

import requests
from tf_package import digest


def origin(variable):
    value = os.environ[variable].rstrip("/")
    url = urlsplit(value)
    if (
        not url.hostname
        or url.username
        or url.password
        or url.path
        or url.query
        or url.fragment
        or not (
            url.scheme == "https"
            or url.scheme == "http"
            and url.hostname in ("localhost", "127.0.0.1", "::1")
        )
    ):
        raise ValueError(f"Invalid origin in {variable}")
    return value


class Account:
    def __init__(self, corpus):
        self.api = origin("CORPORA_API_URL")
        self.base = f"{self.api}/v1/corpora/{UUID(str(corpus))}"
        self.headers = {"Authorization": "Bearer " + os.environ["CORPORA_USER_TOKEN"]}
        self.metadata = None

    def request(self, method, url, *, missing_ok=False, **kwargs):
        headers = {**self.headers, **kwargs.pop("headers", {})}
        response = requests.request(
            method, url, timeout=120, allow_redirects=False, headers=headers, **kwargs
        )
        if missing_ok and response.status_code == 404:
            return None
        if not 200 <= response.status_code < 300:
            raise ValueError(f"{method} {urlsplit(url).path} returned HTTP {response.status_code}")
        return response

    def refresh(self):
        self.metadata = self.request("GET", self.base + "/metadata").json()

    def update(self, bookmark):
        properties = {**self.metadata["properties"], "leaf": bookmark}
        self.metadata = self.request(
            "PATCH",
            self.base + "/metadata",
            json={
                "expected_revision": self.metadata["revision"],
                "properties": properties,
            },
        ).json()

    def publish(self, package):
        info = json.loads((package / "package.json").read_text())
        dataset = (package / "dataset.corpus").read_bytes()
        if digest(dataset) != info["sha256"]:
            raise ValueError("Packaged corpus changed")
        result = self.request(
            "POST", self.api + "/v1/corpora", json={"id": info["corpus"], "title": info["title"]}
        ).json()
        if result["id"] != info["corpus"] or result["state"] != "repository_created":
            raise ValueError("Corpus provisioning is incomplete. Retry the same package.")
        self.refresh()
        prior = self.metadata["properties"].get("leaf")
        if prior:
            if prior["operation"] != info["operation"] or prior["sha256"] != info["sha256"]:
                raise ValueError("Corpus already has a different saved Leaf version")
            return
        owner = UUID(self.metadata["owner_id"])
        storage = origin("SUPABASE_URL")
        objects = {}
        for name, sha in info["artifacts"].items():
            if name not in {"source", "conversion.zip"}:
                raise ValueError("Unexpected package artifact")
            data = (package / name).read_bytes()
            if digest(data) != sha:
                raise ValueError("Source or conversion artifact changed")
            key = f"{owner}/{UUID(info['operation'])}/{name}-{sha}"
            self.request(
                "POST",
                storage + "/storage/v1/object/project-corpora/" + key,
                headers={
                    "apikey": os.environ["SUPABASE_ANON_KEY"],
                    "x-upsert": "true",
                    "Content-Type": "application/octet-stream",
                },
                data=data,
            )
            objects[name] = {"key": key, "sha256": sha}
        # A previous attempt may have committed before its response arrived.
        # Read the retained operation before retrying with a newer metadata revision.
        status = self.request(
            "GET", self.base + "/imports/" + str(UUID(info["operation"])), missing_ok=True
        )
        if status is None:
            imported = self.request(
                "POST",
                self.base + "/imports",
                data={
                    "operation_id": info["operation"],
                    "expected_revision": self.metadata["revision"],
                },
                files={"file": ("dataset.corpus", dataset, "application/zip")},
            ).json()
        else:
            imported = status.json()
        if (
            imported["state"] != "completed"
            or imported["corpus_id"] != info["corpus"]
            or imported["operation_id"] != info["operation"]
            or imported["sequence"] != 1
        ):
            raise ValueError(
                f"Import {info['operation']} is {imported['state']}. Inspect its status."
            )
        history = self.request("GET", self.base + "/versions?before=2&limit=1").json()
        versions = history["versions"]
        if (
            history["corpus_id"] != info["corpus"]
            or len(versions) != 1
            or versions[0]["operation_id"] != info["operation"]
            or versions[0]["sequence"] != 1
            or not re.fullmatch("[0-9a-f]{40}", versions[0]["commit_sha"])
        ):
            raise ValueError("Could not resolve the imported version")
        # An existing operation ID alone does not prove which bytes it imported.
        self.download(1, versions[0]["commit_sha"], info["sha256"])
        self.refresh()
        if "leaf" in self.metadata["properties"]:
            raise ValueError("Another session saved this view. Reopen the corpus.")
        self.update(
            {
                "operation": info["operation"],
                "sequence": 1,
                "commit": versions[0]["commit_sha"],
                "sha256": info["sha256"],
                "bucket": "project-corpora",
                "objects": objects,
                "source_name": info["source_name"],
                "view": {},
            }
        )

    def reopen(self):
        self.refresh()
        bookmark = self.metadata["properties"]["leaf"]
        data = self.download(bookmark["sequence"], bookmark["commit"], bookmark["sha256"])
        return data, bookmark["view"]

    def download(self, sequence, commit, sha256):
        if not re.fullmatch("[0-9a-f]{40}", commit):
            raise ValueError("Invalid Leaf commit")
        data = self.request(
            "GET",
            self.base + f"/versions/{int(sequence)}/archive",
            params={"commit": commit},
        ).content
        if digest(data) != sha256:
            raise ValueError("Downloaded archive differs from saved corpus")
        return data

    def save_view(self, view):
        self.update({**self.metadata["properties"]["leaf"], "view": view})
