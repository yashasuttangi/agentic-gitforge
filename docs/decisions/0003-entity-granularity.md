# 0003: Entity granularity and line attribution

**Context.** DEVELOPMENT.md §6 defines an entity as a function, method, or class. Nesting
needs a rule, both for which definitions count and for which entity a line belongs to.

**Decision.**
- Entities: top-level functions and classes, plus methods and nested classes inside classes
  (recursively). Qualnames are dotted: `Cart.add_item`, `Outer.Inner.deep`.
- Functions nested inside functions are *not* entities; they are part of the enclosing function.
- A decorated definition's range includes its decorators.
- For matching, each line belongs to its **innermost** entity, so a class keeps only its own
  lines (header, attributes, docstring) and each method keeps its body.
- An entity's **version** hashes its full normalized source, so a class's version changes when
  any of its methods change.

**Alternatives.** Treat nested functions as entities (`f.<locals>.g`), which adds noise since
agents edit them as part of the parent. Attribute lines to every enclosing entity, which would
make seeing one method look like seeing the whole class.

**Consequences.** Module-level code (imports, constants such as `TAX_RATES`) is not tracked.
Revisit this if staleness misses come from module-level changes.
