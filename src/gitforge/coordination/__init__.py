"""Coordination: a coordinator agent decides what blocked agents do (ADR 0015, layer 2).

Waiting (``wait_for_release``) settles most overlaps without any model. What waiting cannot
settle is escalated here: a wait that would deadlock, a wait that timed out, or an agent's
own ``request_coordination`` (e.g. its task contradicts another agent's). GitForge groups
overlapping requests into a *case* and starts the coordinator agent on it. The coordinator
sees the agents' tasks, claims, waits and diffs, and answers with ``resolve_case``: an
instruction per agent, claims to take away, and who gets an entity next. GitForge applies
the claim changes itself, returns the instructions to the blocked agents, and delivers the
others into the running agents' next model calls.

Cases run one at a time, so two coordinators never make contradictory decisions.
"""
