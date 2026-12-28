"""Activity log and change-proposal review queue.

Agents, jobs and people record customer interactions as ``Activity`` rows and
suggest record changes as ``ChangeProposal`` rows. A proposal waits until a person
accepts it, which applies it through the guarded MCP write path
(``crm_app.mcp.update_record`` / ``create_record``) as the reviewer. A safe change
by a named agent can be applied at once, as that agent, and undone by a reviewer
(``auto_apply``); that has a switch of its own, ``AGENT_AUTO_APPLY_ENABLED``.

All of it is off until ``AGENT_ACTIVITY_WRITES_ENABLED``, ``CHANGE_PROPOSALS_ENABLED``
and ``AGENT_AUTO_APPLY_ENABLED`` are switched on. Undoing always works. Nothing in this app sends email
or calls an external service.
"""
