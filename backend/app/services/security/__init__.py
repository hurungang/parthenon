"""Control Center security services: secret audit and backfill.

These modules are Control Center only — they import the credential vault,
the tenant key store, and the ORM. Agent Runtime and Communication Hub must
never import them.
"""
