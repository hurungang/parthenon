"""Platform-scoped email services (Control Center only).

The platform email integration is a singleton, tenant-agnostic sender used for
account lifecycle mail (registration verification, password reset,
password-changed notices) and operator test sends.  It is deliberately separate
from the tenant notification channel stack: no tenant, no channel, no recipient
group and no ``NotificationLog``.
"""
