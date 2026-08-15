# Track B worked example — computer science tutorial with explanation

Topic: hash tables. Seven beats: problem -> structure -> invariant -> a real
executable model -> structure after an operation -> takeaways.

```json
{
  "title": "Hash Tables Explained",
  "files": {"hash_demo.py": ""},
  "active_file": "hash_demo.py",
  "steps": [
    {"action": "slide", "say": "How do we look up a value instantly, without scanning a whole list?",
     "slide": {"title": "The Problem", "bullets": [
        "A list lookup is O(n) — check every item",
        "We want O(1): go straight to the answer"]}},

    {"action": "diagram", "say": "A hash table maps each key to a slot using a hash function, so lookup is direct.",
     "diagram": {"title": "HASH TABLE", "nodes": [
        {"id": "tbl", "shape": "hash_table", "color": "cyan", "x": 400, "y": 200, "w": 480, "h": 320}
     ], "edges": [], "annotations": []}},

    {"action": "whiteboard", "say": "The key idea: same key always hashes to the same slot. Collisions are handled by chaining.",
     "whiteboard": {"lines": ["hash(key) -> slot index", "collision -> chain in that slot"]}},

    {"action": "type", "say": "Here's a tiny hash table in Python: a list of buckets, and a simple hash function.",
     "file": "hash_demo.py",
     "add": "table = [[] for _ in range(8)]\n\ndef put(key, value):\n    idx = hash(key) % len(table)\n    table[idx].append((key, value))\n"},

    {"action": "run", "say": "We defined put; it has no output yet, since nothing calls it.",
     "file": "hash_demo.py", "cmd": "python hash_demo.py",
     "output": ""},

    {"action": "type", "say": "Now we look a value up: hash the key again, then scan just that one bucket.",
     "file": "hash_demo.py",
     "add": "def get(key):\n    idx = hash(key) % len(table)\n    for k, v in table[idx]:\n        if k == key:\n            return v\n    return None\n\nput(\"name\", \"Alice\")\nput(\"age\", 30)\nprint(get(\"name\"))\n"},

    {"action": "run", "say": "Output is Alice — get found it in one bucket scan, not a search through everything.",
     "file": "hash_demo.py", "cmd": "python hash_demo.py", "output": "Alice"},

    {"action": "slide", "say": "Hash tables trade a little memory for average O(1) lookup by spreading keys across buckets.",
     "slide": {"title": "Takeaways", "bullets": [
        "hash(key) picks a bucket",
        "collisions chain within a bucket",
        "average-case O(1) lookup, O(n) worst case"],
       "highlight": "Fast lookup = good hash + enough buckets"}}
  ]
}
```

Notes on why this shape works:
- The `run` step at the halfway point deliberately has an EMPTY `output` —
  `put()` has no return value and nothing calls `print` yet, so honest
  output is nothing (`validate_script.py` flags this as the low-severity
  `W-OUTPUT-NO-PRINT`, worth keeping since it's correct). Compare with the
  final `run`, where `output: "Alice"` is exactly what `print(get("name"))`
  produces — `validate_script.py --execute` confirms this script is clean.
- The CS theory point (hashing, collisions, O(1)) is carried by the
  `whiteboard` and `slide` steps; the `type`/`run` pair exists so the
  abstract claim is backed by something that actually runs, per rule R2 in
  `SKILL.md`.
- Diagram uses the `hash_table` shape specifically (from `shapes.md`'s
  `data_structure` category) — not a generic box.
