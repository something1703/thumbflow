"""Build-time constants (contracts §7: FAULT_MODE is a build arg, not runtime config).

The committed copy always says "none". `build.sh` rewrites this file in the staging directory only when the
canary-rollback rehearsal (Phase 4.9 / E7b) asks for an `api_5xx` build; the source tree is never modified.
"""

FAULT_MODE = "none"
