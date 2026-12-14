"""Drive a bundle's sidecar: convert a source to .corpus, then query the archive."""

import json
import subprocess
import sys

corpora, source, output = sys.argv[1:4]
sidecar = subprocess.Popen(
    [corpora, "sidecar", "--protocol", "1"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    text=True,
)


def send(message):
    sidecar.stdin.write(json.dumps({"protocol": 1, **message}) + "\n")
    sidecar.stdin.flush()


def receive():
    line = sidecar.stdout.readline()
    if not line:
        sys.exit("smoke: the sidecar closed early")
    return json.loads(line)


assert receive()["type"] == "ready"
send({"type": "start", "request_id": "c1", "operation": "source_to_corpus",
      "input": {"path": source}, "output": {"path": output}})
phases = set()
while True:
    event = receive()
    if event["type"] == "error":
        sys.exit(f"smoke: start refused: {event}")
    if event["type"] == "progress":
        phases.add(event["phase"])
    if event["type"] == "finished":
        if event["outcome"] != "succeeded":
            sys.exit(f"smoke: conversion failed: {event}")
        break
missing = {"validating", "converting", "validating_corpus", "finalizing"} - phases
if missing:
    sys.exit(f"smoke: phases never reported: {sorted(missing)}")
send({"type": "query", "request_id": "q1", "corpus": {"path": output}, "query": {"op": "overview"}})
answer = receive()
if answer.get("type") != "query_result" or not answer["result"]["types"]:
    sys.exit(f"smoke: query failed: {answer}")
sidecar.stdin.close()
sidecar.wait(timeout=30)
print(f"smoke: converted and read {answer['result']['nodes']} nodes")
