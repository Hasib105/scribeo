"""Guard against catalog.py drifting back into the old BUILTIN_SHAPES fiction.

Parses manim_engine.py and manim_icons.py with `ast` (no `import manim`, so this
runs in a fraction of a second and needs no extra dependency) to find every
shape string the dispatcher actually compares against, then diffs that set
against catalog.SHAPES. Run directly: `python tests/test_catalog_sync.py`.
"""

from __future__ import annotations

import ast
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import catalog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _string_literals(node) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        out = []
        for elt in node.elts:
            out.extend(_string_literals(elt))
        return out
    return []


def _implemented_in_manim_engine() -> set[str]:
    path = os.path.join(ROOT, "manim_engine.py")
    tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    names: set[str] = set()

    class Visitor(ast.NodeVisitor):
        def visit_Assign(self, node):
            # ICON_SHAPES = {...}
            if (
                len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "ICON_SHAPES"
            ):
                names.update(_string_literals(node.value))
            self.generic_visit(node)

        def visit_Compare(self, node):
            # shape == "x"  /  shape in ("a", "b")
            left_is_shape = isinstance(node.left, ast.Name) and node.left.id == "shape"
            if left_is_shape:
                for op, comparator in zip(node.ops, node.comparators, strict=False):
                    if isinstance(op, (ast.Eq, ast.In)):
                        names.update(_string_literals(comparator))
            self.generic_visit(node)

    Visitor().visit(tree)
    return names


def _implemented_in_manim_icons() -> set[str]:
    path = os.path.join(ROOT, "manim_icons.py")
    tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    names: set[str] = set()

    class Visitor(ast.NodeVisitor):
        def visit_Compare(self, node):
            left_is_shape = isinstance(node.left, ast.Name) and node.left.id == "shape"
            if left_is_shape:
                for op, comparator in zip(node.ops, node.comparators, strict=False):
                    if isinstance(op, (ast.Eq, ast.In)):
                        names.update(_string_literals(comparator))
            self.generic_visit(node)

    Visitor().visit(tree)
    return names


def implemented_shapes() -> set[str]:
    return _implemented_in_manim_engine() | _implemented_in_manim_icons()


def main() -> int:
    implemented = implemented_shapes()
    cataloged = catalog.all_names()

    failures = []

    fictional = cataloged - implemented - set(catalog.DEAD_SHAPES)
    # 'box'/'rectangle' is the implicit else-branch default, never matched by a
    # literal comparison, so it will never show up in `implemented` — expected.
    fictional -= {"box", "rectangle"}
    if fictional:
        failures.append(
            f"catalog.py documents shapes with no real implementation: {sorted(fictional)}"
        )

    undocumented = implemented - cataloged
    if undocumented:
        failures.append(
            f"manim_engine.py/manim_icons.py implement shapes missing from catalog.py: "
            f"{sorted(undocumented)}"
        )

    dead_but_cataloged = set(catalog.DEAD_SHAPES) & cataloged
    if dead_but_cataloged:
        failures.append(
            f"DEAD_SHAPES entries must not also appear as real catalog entries: "
            f"{sorted(dead_but_cataloged)}"
        )

    engine_path = os.path.join(ROOT, "manim_engine.py")
    engine_tree = ast.parse(open(engine_path, encoding="utf-8").read(), filename=engine_path)
    has_builtin_shapes_const = any(
        isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "BUILTIN_SHAPES"
        for n in ast.walk(engine_tree)
    )
    if has_builtin_shapes_const:
        failures.append(
            "manim_engine.BUILTIN_SHAPES still exists — it is dead/fictional data "
            "that catalog.py replaces. Delete it (Phase 6)."
        )

    skill_shapes_path = os.path.join(
        ROOT, ".claude", "skills", "tutorial-video", "references", "shapes.md"
    )
    if os.path.exists(skill_shapes_path):
        on_disk = open(skill_shapes_path, encoding="utf-8").read()
        generated = catalog.catalog_markdown()
        if on_disk != generated:
            failures.append(
                "the skill's references/shapes.md is stale — regenerate with: "
                "python -c \"import catalog; open(r'.claude/skills/tutorial-video/references/shapes.md', "
                "'w', encoding='utf-8').write(catalog.catalog_markdown())\""
            )

    if failures:
        print("FAIL: catalog.py is out of sync with the real shape dispatch:\n")
        for f in failures:
            print(" -", f)
        return 1

    print(
        f"OK: catalog.py matches the renderer ({len(cataloged)} names, "
        f"{len(implemented)} implemented literals, {len(catalog.DEAD_SHAPES)} dead)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
