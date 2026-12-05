# Security policy

AnshPy does not download or install packages at runtime. Integrations are
imported only after the application explicitly accesses their aliases. PyPI
provenance and vulnerability lookups are explicit commands. Provenance output
is informational and is not cryptographically verified by AnshPy.

Plugin entry points are not executed during discovery. A consuming project must
allowlist an exact `distribution:entry-point` identifier, then explicitly load
it through `anshpy.plugins` or `anshpy plugins validate`. Loading an allowlisted
plugin executes third-party code, which has the same trust implications as
importing any other package.

Please do not publish details of a suspected vulnerability before maintainers
have had a chance to investigate. Use the repository host's private
vulnerability reporting feature when available; otherwise contact the
maintainers privately.

Before publishing releases, configure protected release workflows and trusted
publishing where supported. Provenance helps identify where an artifact came
from; it does not establish that the code itself is safe.
