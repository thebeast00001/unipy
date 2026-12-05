"""Validated, immutable metadata for AnshPy integrations."""

from __future__ import annotations

import keyword
import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal
from urllib.parse import quote

SupportTier = Literal["core", "supported", "experimental"]
SourceType = Literal["standard-library", "third-party"]
REGISTRY_VERSION = "1.3.0"


@dataclass(frozen=True, slots=True)
class IntegrationSpec:
    """Describe one public alias and its upstream package and support notes."""

    alias: str
    module_name: str
    distribution_name: str | None
    extra: str | None
    category: str
    tags: tuple[str, ...]
    support_tier: SupportTier
    description: str
    python_note: str
    platform_note: str
    tested_version_range: str | None = None

    @property
    def source_type(self) -> SourceType:
        """Return whether the integration is built into Python or third-party."""
        if self.distribution_name is None:
            return "standard-library"
        return "third-party"

    @property
    def advisory_urls(self) -> Mapping[str, str]:
        """Return offline advisory links when this record maps to a distribution."""
        if self.distribution_name is None:
            return MappingProxyType({})
        project = quote(self.distribution_name, safe="")
        return MappingProxyType(
            {
                "pypi": f"https://pypi.org/project/{project}/",
                "osv": f"https://osv.dev/list?q={project}",
            }
        )


@dataclass(frozen=True, slots=True)
class DeprecatedAlias:
    """Describe a compatibility alias and its migration path."""

    alias: str
    replacement_alias: str
    deprecated_in: str
    removal_in: str | None
    migration_note: str


class RegistryValidationError(ValueError):
    """Raised when integration metadata is duplicated or malformed."""

    def __init__(self, issues: Iterable[str]) -> None:
        self.issues = tuple(issues)
        super().__init__("Invalid AnshPy integration registry:\n- " + "\n- ".join(self.issues))


def validate_registry(
    specs: Iterable[IntegrationSpec], *, reserved_names: Collection[str] = ()
) -> None:
    """Reject duplicate aliases and malformed or conflicting metadata."""
    entries = tuple(specs)
    issues: list[str] = []
    aliases: set[str] = set()
    categories: set[str] = set()
    normalized_reserved = {unicodedata.normalize("NFKC", name) for name in reserved_names}

    for position, spec in enumerate(entries):
        if not isinstance(spec, IntegrationSpec):
            issues.append(f"entry {position} is not an IntegrationSpec")
            continue

        if not isinstance(spec.alias, str):
            issues.append(f"entry {position} has invalid alias {spec.alias!r}")
        else:
            normalized_alias = unicodedata.normalize("NFKC", spec.alias)
            if (
                not spec.alias.isidentifier()
                or not normalized_alias.isidentifier()
                or normalized_alias != spec.alias
                or spec.alias.startswith("_")
                or normalized_alias.startswith("_")
            ):
                issues.append(f"entry {position} has invalid alias {spec.alias!r}")
            elif keyword.iskeyword(normalized_alias):
                issues.append(f"alias {spec.alias!r} is a Python keyword")
            elif normalized_alias in aliases:
                issues.append(f"duplicate or normalization-colliding alias {spec.alias!r}")
            else:
                aliases.add(normalized_alias)

        if (
            not isinstance(spec.module_name, str)
            or not spec.module_name
            or any(
                not part.isidentifier() or unicodedata.normalize("NFKC", part) != part
                for part in spec.module_name.split(".")
            )
        ):
            issues.append(f"{spec.alias!r} has invalid import path {spec.module_name!r}")

        if spec.distribution_name is None:
            if spec.extra is not None:
                issues.append(f"standard-library alias {spec.alias!r} cannot define an extra")
        elif (
            not isinstance(spec.distribution_name, str)
            or re.fullmatch(r"[A-Za-z0-9]+(?:[-_.]+[A-Za-z0-9]+)*", spec.distribution_name) is None
        ):
            issues.append(f"{spec.alias!r} has an invalid distribution name")

        if spec.extra is not None and (
            not isinstance(spec.extra, str)
            or re.fullmatch(r"[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*", spec.extra) is None
        ):
            issues.append(f"{spec.alias!r} has an invalid optional extra {spec.extra!r}")

        if not isinstance(spec.category, str):
            issues.append(f"{spec.alias!r} has an invalid category {spec.category!r}")
        else:
            normalized_category = unicodedata.normalize("NFKC", spec.category)
            if (
                not spec.category.isidentifier()
                or not normalized_category.isidentifier()
                or normalized_category != spec.category
                or spec.category.startswith("_")
                or normalized_category.startswith("_")
                or keyword.iskeyword(normalized_category)
            ):
                issues.append(f"{spec.alias!r} has an invalid category {spec.category!r}")
            else:
                categories.add(normalized_category)

        if spec.support_tier not in ("core", "supported", "experimental"):
            issues.append(f"{spec.alias!r} has invalid support tier {spec.support_tier!r}")

        if (
            not isinstance(spec.tags, tuple)
            or any(not isinstance(tag, str) or not tag.strip() for tag in spec.tags)
            or (
                len({tag.casefold() for tag in spec.tags if isinstance(tag, str)}) != len(spec.tags)
            )
        ):
            issues.append(f"{spec.alias!r} has invalid or duplicate tags")

        for field_name in ("description", "python_note", "platform_note"):
            value = getattr(spec, field_name)
            if not isinstance(value, str) or not value.strip():
                issues.append(f"{spec.alias!r} has an empty or invalid {field_name}")
        if spec.tested_version_range is not None and (
            not isinstance(spec.tested_version_range, str) or not spec.tested_version_range.strip()
        ):
            issues.append(f"{spec.alias!r} has an invalid tested version range")

    for alias in aliases:
        if alias in categories:
            issues.append(f"alias {alias!r} conflicts with a category namespace")
        if alias in normalized_reserved:
            issues.append(f"alias {alias!r} conflicts with a reserved AnshPy attribute")
    for category in categories:
        if category in normalized_reserved:
            issues.append(f"category {category!r} conflicts with a reserved AnshPy attribute")

    if issues:
        raise RegistryValidationError(issues)


_CORE_SPECS = (
    IntegrationSpec(
        alias="np",
        module_name="numpy",
        distribution_name="numpy",
        extra="numpy",
        category="data",
        tags=("arrays", "numerical", "scientific-computing"),
        support_tier="supported",
        description="Numerical arrays and scientific computing.",
        python_note=(
            "AnshPy compatibility CI tests Python 3.11 and 3.14 endpoints; consult NumPy for its "
            "full supported range."
        ),
        platform_note=(
            "AnshPy integration CI targets Windows, macOS, and Linux; "
            "available wheels depend on NumPy's release."
        ),
    ),
    IntegrationSpec(
        alias="pd",
        module_name="pandas",
        distribution_name="pandas",
        extra="pandas",
        category="data",
        tags=("dataframes", "tabular-data", "analysis"),
        support_tier="supported",
        description="Tabular data structures and data analysis.",
        python_note=(
            "AnshPy compatibility CI tests Python 3.11 and 3.14 endpoints; consult pandas for its "
            "full supported range."
        ),
        platform_note=(
            "AnshPy integration CI targets Windows, macOS, and Linux; "
            "available wheels depend on pandas and its dependencies."
        ),
    ),
    IntegrationSpec(
        alias="requests",
        module_name="requests",
        distribution_name="requests",
        extra="requests",
        category="web",
        tags=("http", "networking", "web"),
        support_tier="supported",
        description="HTTP requests for web APIs and services.",
        python_note=(
            "AnshPy compatibility CI tests Python 3.11 and 3.14 endpoints; "
            "consult Requests for its "
            "full supported range."
        ),
        platform_note=("AnshPy integration CI targets Windows, macOS, and Linux."),
    ),
    IntegrationSpec(
        alias="httpx",
        module_name="httpx",
        distribution_name="httpx",
        extra="httpx",
        category="web",
        tags=("http", "async", "networking"),
        support_tier="supported",
        description="Sync and async HTTP client.",
        python_note=(
            "AnshPy compatibility CI tests Python 3.11 and 3.14 endpoints; consult HTTPX for its "
            "full supported range."
        ),
        platform_note=("AnshPy integration CI targets Windows, macOS, and Linux."),
    ),
    IntegrationSpec(
        alias="rich",
        module_name="rich",
        distribution_name="rich",
        extra="rich",
        category="devtools",
        tags=("terminal", "formatting"),
        support_tier="supported",
        description="Rich text and formatting for terminals.",
        python_note=(
            "AnshPy compatibility CI tests Python 3.11 and 3.14 endpoints; consult Rich for its "
            "full supported range."
        ),
        platform_note=("AnshPy integration CI targets Windows, macOS, and Linux."),
    ),
    IntegrationSpec(
        alias="click",
        module_name="click",
        distribution_name="click",
        extra="click",
        category="devtools",
        tags=("cli", "arguments"),
        support_tier="supported",
        description="Composable command-line interfaces.",
        python_note=(
            "AnshPy compatibility CI tests Python 3.11 and 3.14 endpoints; consult Click for its "
            "full supported range."
        ),
        platform_note=("AnshPy integration CI targets Windows, macOS, and Linux."),
    ),
    IntegrationSpec(
        alias="random",
        module_name="random",
        distribution_name=None,
        extra=None,
        category="stdlib",
        tags=("randomness", "sampling", "standard-library"),
        support_tier="core",
        description="Pseudo-random numbers, choices, and sampling from Python's standard library.",
        python_note=("AnshPy requires Python 3.11 or newer; core CI targets Python 3.11–3.14."),
        platform_note=("Core CI targets Windows, macOS, and Linux."),
    ),
)


def _standard_library_spec(
    alias: str,
    module_name: str,
    category: str,
    tags: tuple[str, ...],
    description: str,
) -> IntegrationSpec:
    """Build a core record for a standard-library module."""
    return IntegrationSpec(
        alias=alias,
        module_name=module_name,
        distribution_name=None,
        extra=None,
        category=category,
        tags=("standard-library", *tags),
        support_tier="core",
        description=description,
        python_note="Part of Python 3.11+; AnshPy core CI targets Python 3.11–3.14.",
        platform_note="AnshPy core CI targets Windows, macOS, and Linux.",
    )


def _experimental_spec(
    alias: str,
    module_name: str,
    distribution_name: str,
    category: str,
    tags: tuple[str, ...],
    description: str,
) -> IntegrationSpec:
    """Build metadata for a mapped upstream package that AnshPy CI does not cover yet."""
    return IntegrationSpec(
        alias=alias,
        module_name=module_name,
        distribution_name=distribution_name,
        extra=None,
        category=category,
        tags=tags,
        support_tier="experimental",
        description=description,
        python_note=(
            f"Not covered by AnshPy integration CI yet; consult {distribution_name} "
            "for supported Python versions."
        ),
        platform_note=(
            f"Not covered by AnshPy integration CI yet; consult {distribution_name} "
            "for platform and wheel support."
        ),
    )


_STANDARD_LIBRARY_MODULES = (
    (
        "math",
        "math",
        "science",
        ("mathematics", "numeric"),
        "Mathematical functions and constants.",
    ),
    (
        "statistics",
        "statistics",
        "science",
        ("statistics", "numeric"),
        "Statistics for numeric data.",
    ),
    ("datetime", "datetime", "dates", ("dates", "time"), "Date and time types."),
    ("time", "time", "dates", ("clocks", "time"), "Clock and time conversion functions."),
    (
        "calendar",
        "calendar",
        "dates",
        ("calendars", "dates"),
        "Calendar calculations and formatting.",
    ),
    (
        "decimal",
        "decimal",
        "science",
        ("numeric", "precision"),
        "Decimal floating-point arithmetic.",
    ),
    ("fractions", "fractions", "science", ("numeric", "rational"), "Rational number arithmetic."),
    ("json", "json", "data", ("json", "serialization"), "JSON encoding and decoding."),
    ("csv", "csv", "data", ("csv", "tabular-data"), "CSV reading and writing."),
    ("sqlite3", "sqlite3", "database", ("sql", "database"), "SQLite database access."),
    ("pathlib", "pathlib", "filesystem", ("paths", "files"), "Object-oriented filesystem paths."),
    ("os", "os", "filesystem", ("files", "process"), "Operating-system interfaces."),
    ("shutil", "shutil", "filesystem", ("files", "copy"), "High-level file operations."),
    (
        "tempfile",
        "tempfile",
        "filesystem",
        ("files", "temporary"),
        "Temporary files and directories.",
    ),
    ("glob", "glob", "filesystem", ("files", "patterns"), "Pathname pattern matching."),
    ("fnmatch", "fnmatch", "filesystem", ("files", "patterns"), "Unix-style filename matching."),
    ("zipfile", "zipfile", "archive", ("archives", "zip"), "ZIP archive reading and writing."),
    ("tarfile", "tarfile", "archive", ("archives", "tar"), "TAR archive reading and writing."),
    ("gzip", "gzip", "archive", ("compression", "gzip"), "GZIP file compression."),
    ("bz2", "bz2", "archive", ("compression", "bzip2"), "BZIP2 file compression."),
    ("lzma", "lzma", "archive", ("compression", "lzma"), "LZMA file compression."),
    (
        "hashlib",
        "hashlib",
        "security",
        ("hashing", "cryptography"),
        "Secure hash and message digest algorithms.",
    ),
    ("hmac", "hmac", "security", ("hashing", "cryptography"), "Keyed-hash message authentication."),
    (
        "secrets",
        "secrets",
        "security",
        ("randomness", "security"),
        "Cryptographically strong random values.",
    ),
    (
        "base64",
        "base64",
        "encoding",
        ("encoding", "binary"),
        "Base16, Base32, Base64, and Base85 encoding.",
    ),
    ("struct", "struct", "encoding", ("binary", "packing"), "Binary data packing and unpacking."),
    ("re", "re", "text", ("regular-expressions", "text"), "Regular expression operations."),
    ("string", "string", "text", ("text", "templates"), "String constants and templates."),
    ("textwrap", "textwrap", "text", ("text", "formatting"), "Text wrapping and dedenting."),
    (
        "unicodedata",
        "unicodedata",
        "text",
        ("unicode", "text"),
        "Unicode character database access.",
    ),
    (
        "collections",
        "collections",
        "data",
        ("containers", "data-structures"),
        "Specialized container data types.",
    ),
    ("array", "array", "data", ("arrays", "numeric"), "Compact arrays of basic values."),
    (
        "dataclasses",
        "dataclasses",
        "runtime",
        ("classes", "data-model"),
        "Data class generation helpers.",
    ),
    ("enum", "enum", "runtime", ("classes", "constants"), "Enumeration types."),
    ("typing", "typing", "runtime", ("typing", "annotations"), "Type hint support."),
    (
        "functools",
        "functools",
        "runtime",
        ("functions", "decorators"),
        "Higher-order functions and callable utilities.",
    ),
    (
        "itertools",
        "itertools",
        "runtime",
        ("iteration", "iterators"),
        "Fast iterator building blocks.",
    ),
    (
        "contextlib",
        "contextlib",
        "runtime",
        ("context-managers", "resources"),
        "Utilities for context managers.",
    ),
    ("logging", "logging", "devtools", ("logging", "diagnostics"), "Flexible application logging."),
    ("argparse", "argparse", "devtools", ("cli", "arguments"), "Command-line argument parsing."),
    (
        "abc",
        "abc",
        "runtime",
        ("classes", "abstract-base-classes"),
        "Abstract base classes and interface support.",
    ),
    (
        "ast",
        "ast",
        "devtools",
        ("syntax", "parsing"),
        "Python abstract syntax tree parsing and construction.",
    ),
    (
        "asyncio",
        "asyncio",
        "runtime",
        ("async", "concurrency"),
        "Asynchronous I/O, tasks, and event loops.",
    ),
    (
        "bisect",
        "bisect",
        "data",
        ("sorting", "search"),
        "Binary search and insertion in sorted lists.",
    ),
    (
        "builtins",
        "builtins",
        "runtime",
        ("builtins", "language"),
        "Python built-in functions, exceptions, and types.",
    ),
    (
        "cmath",
        "cmath",
        "science",
        ("mathematics", "complex-numbers"),
        "Mathematical functions for complex numbers.",
    ),
    (
        "cmd",
        "cmd",
        "devtools",
        ("cli", "interactive"),
        "Framework for line-oriented command interpreters.",
    ),
    (
        "code",
        "code",
        "devtools",
        ("interactive", "execution"),
        "Interactive Python interpreter support.",
    ),
    (
        "codecs",
        "codecs",
        "encoding",
        ("text", "encoding"),
        "Codec registry and base classes for text encodings.",
    ),
    (
        "codeop",
        "codeop",
        "devtools",
        ("interactive", "compilation"),
        "Compile Python code entered interactively.",
    ),
    (
        "collections_abc",
        "collections.abc",
        "data",
        ("containers", "typing"),
        "Abstract interfaces for container and iterable types.",
    ),
    (
        "futures",
        "concurrent.futures",
        "runtime",
        ("concurrency", "threads", "processes"),
        "Asynchronous execution with thread and process pools.",
    ),
    (
        "configparser",
        "configparser",
        "configuration",
        ("ini", "configuration"),
        "Read and write INI-style configuration files.",
    ),
    ("copy", "copy", "runtime", ("objects", "copying"), "Shallow and deep copy operations."),
    (
        "copyreg",
        "copyreg",
        "runtime",
        ("serialization", "pickle"),
        "Customize object serialization support.",
    ),
    (
        "cprofile",
        "cProfile",
        "devtools",
        ("profiling", "performance"),
        "Deterministic profiling using the C implementation.",
    ),
    ("dis", "dis", "devtools", ("bytecode", "introspection"), "Disassemble Python bytecode."),
    (
        "email_message",
        "email.message",
        "web",
        ("email", "messages"),
        "Represent and manipulate email messages.",
    ),
    (
        "filecmp",
        "filecmp",
        "filesystem",
        ("files", "comparison"),
        "Compare files and directory trees.",
    ),
    (
        "fileinput",
        "fileinput",
        "filesystem",
        ("files", "streams"),
        "Iterate over lines from files and standard input.",
    ),
    (
        "getpass",
        "getpass",
        "security",
        ("passwords", "terminal"),
        "Read passwords and identify the current user.",
    ),
    (
        "gettext",
        "gettext",
        "text",
        ("localization", "translations"),
        "Internationalization and message translation.",
    ),
    (
        "graphlib",
        "graphlib",
        "data",
        ("graphs", "algorithms"),
        "Topological sorting for directed graphs.",
    ),
    ("html", "html", "text", ("html", "escaping"), "HTML escaping and entity utilities."),
    (
        "http_client",
        "http.client",
        "web",
        ("http", "networking"),
        "Low-level HTTP client protocol support.",
    ),
    (
        "importlib",
        "importlib",
        "runtime",
        ("imports", "modules"),
        "Import machinery, resources, and package metadata.",
    ),
    (
        "inspect",
        "inspect",
        "devtools",
        ("introspection", "reflection"),
        "Inspect live objects, callables, and source code.",
    ),
    (
        "io",
        "io",
        "filesystem",
        ("streams", "text", "binary"),
        "Core stream interfaces and in-memory I/O.",
    ),
    (
        "locale",
        "locale",
        "text",
        ("localization", "formatting"),
        "Locale-aware formatting and conventions.",
    ),
    (
        "marshal",
        "marshal",
        "runtime",
        ("serialization", "code"),
        "Internal Python object serialization support.",
    ),
    (
        "multiprocessing",
        "multiprocessing",
        "runtime",
        ("concurrency", "processes"),
        "Process-based parallelism and shared values.",
    ),
    (
        "operator",
        "operator",
        "runtime",
        ("operators", "functional"),
        "Function forms of Python's built-in operators.",
    ),
    (
        "optparse",
        "optparse",
        "devtools",
        ("cli", "arguments"),
        "Legacy command-line option parsing.",
    ),
    (
        "pdb",
        "pdb",
        "devtools",
        ("debugging", "interactive"),
        "Interactive source-level Python debugger.",
    ),
    (
        "pickle",
        "pickle",
        "data",
        ("serialization", "objects"),
        "Python object serialization and deserialization.",
    ),
    (
        "pickletools",
        "pickletools",
        "devtools",
        ("serialization", "debugging"),
        "Inspect and optimize pickle streams.",
    ),
    (
        "platform",
        "platform",
        "runtime",
        ("system", "environment"),
        "Identify the operating system and Python platform.",
    ),
    (
        "pprint",
        "pprint",
        "text",
        ("formatting", "debugging"),
        "Pretty-print nested Python data structures.",
    ),
    (
        "profile",
        "profile",
        "devtools",
        ("profiling", "performance"),
        "Pure-Python deterministic profiler.",
    ),
    ("pstats", "pstats", "devtools", ("profiling", "statistics"), "Analyze profiler statistics."),
    (
        "queue",
        "queue",
        "runtime",
        ("concurrency", "queues"),
        "Thread-safe queues for concurrent programs.",
    ),
    (
        "reprlib",
        "reprlib",
        "text",
        ("formatting", "representations"),
        "Bounded representations for recursive or large objects.",
    ),
    (
        "runpy",
        "runpy",
        "runtime",
        ("imports", "execution"),
        "Locate and execute Python modules by name.",
    ),
    (
        "sched",
        "sched",
        "runtime",
        ("scheduling", "timers"),
        "Generic event scheduler for delayed tasks.",
    ),
    (
        "select",
        "select",
        "runtime",
        ("io", "networking"),
        "Wait for readiness on I/O streams and sockets.",
    ),
    (
        "selectors",
        "selectors",
        "runtime",
        ("io", "networking"),
        "High-level I/O multiplexing over file objects and sockets.",
    ),
    (
        "shelve",
        "shelve",
        "database",
        ("persistence", "key-value"),
        "Persistent dictionary backed by a local database.",
    ),
    ("signal", "signal", "runtime", ("signals", "processes"), "Handle operating-system signals."),
    ("smtplib", "smtplib", "web", ("email", "smtp"), "Send email using the SMTP protocol."),
    ("socket", "socket", "web", ("networking", "sockets"), "Low-level networking interfaces."),
    (
        "socketserver",
        "socketserver",
        "web",
        ("networking", "servers"),
        "Framework for network server implementations.",
    ),
    (
        "ssl",
        "ssl",
        "security",
        ("tls", "networking"),
        "TLS and certificate support for network connections.",
    ),
    (
        "subprocess",
        "subprocess",
        "runtime",
        ("processes", "commands"),
        "Run and communicate with child processes.",
    ),
    (
        "sysconfig",
        "sysconfig",
        "devtools",
        ("python", "environment"),
        "Inspect Python build and installation settings.",
    ),
    (
        "tabnanny",
        "tabnanny",
        "devtools",
        ("syntax", "whitespace"),
        "Detect ambiguous indentation in Python source.",
    ),
    (
        "threading",
        "threading",
        "runtime",
        ("concurrency", "threads"),
        "Thread-based concurrency and synchronization.",
    ),
    (
        "timeit",
        "timeit",
        "devtools",
        ("performance", "timing"),
        "Measure execution time for small code snippets.",
    ),
    ("tokenize", "tokenize", "text", ("syntax", "tokenization"), "Tokenize Python source code."),
    (
        "traceback",
        "traceback",
        "devtools",
        ("exceptions", "diagnostics"),
        "Format and inspect exception tracebacks.",
    ),
    (
        "types",
        "types",
        "runtime",
        ("types", "introspection"),
        "Names for built-in types and dynamic type helpers.",
    ),
    (
        "unittest",
        "unittest",
        "testing",
        ("testing", "test-runner"),
        "Unit testing framework included with Python.",
    ),
    (
        "mock",
        "unittest.mock",
        "testing",
        ("testing", "mocking"),
        "Mock objects and patching for tests.",
    ),
    (
        "urllib_parse",
        "urllib.parse",
        "web",
        ("urls", "encoding"),
        "Parse and construct URLs and query strings.",
    ),
    (
        "urllib_request",
        "urllib.request",
        "web",
        ("http", "urls"),
        "Open URLs and build HTTP requests.",
    ),
    (
        "uuid",
        "uuid",
        "runtime",
        ("identifiers", "randomness"),
        "Generate universally unique identifiers.",
    ),
    (
        "warnings",
        "warnings",
        "devtools",
        ("diagnostics", "deprecations"),
        "Filter and emit warning messages.",
    ),
    (
        "weakref",
        "weakref",
        "runtime",
        ("memory", "references"),
        "Create weak references and weak collections.",
    ),
    (
        "elementtree",
        "xml.etree.ElementTree",
        "data",
        ("xml", "parsing"),
        "Parse and construct XML trees.",
    ),
    ("zlib", "zlib", "archive", ("compression", "zlib"), "Compress and decompress data with zlib."),
    (
        "tomllib",
        "tomllib",
        "configuration",
        ("toml", "configuration"),
        "Read TOML configuration files.",
    ),
    (
        "ctypes",
        "ctypes",
        "runtime",
        ("foreign-functions", "native"),
        "Call functions in shared libraries and access C data types.",
    ),
)

_EXPERIMENTAL_MODULES = (
    (
        "httpx",
        "httpx",
        "httpx",
        "web",
        ("http", "async", "networking"),
        "Sync and async HTTP client.",
    ),
    (
        "aiohttp",
        "aiohttp",
        "aiohttp",
        "web",
        ("http", "async", "networking"),
        "Async HTTP client and server.",
    ),
    (
        "websockets",
        "websockets",
        "websockets",
        "web",
        ("websocket", "async", "networking"),
        "WebSocket client and server.",
    ),
    ("fastapi", "fastapi", "fastapi", "web", ("api", "asgi", "web"), "ASGI API framework."),
    ("flask", "flask", "flask", "web", ("api", "web", "wsgi"), "Lightweight WSGI web framework."),
    (
        "django",
        "django",
        "Django",
        "web",
        ("api", "web", "framework"),
        "Full-featured web framework.",
    ),
    ("starlette", "starlette", "starlette", "web", ("asgi", "web"), "ASGI toolkit."),
    ("uvicorn", "uvicorn", "uvicorn", "web", ("asgi", "server"), "ASGI server."),
    (
        "pydantic",
        "pydantic",
        "pydantic",
        "validation",
        ("validation", "models"),
        "Data validation using Python type hints.",
    ),
    (
        "pydantic_settings",
        "pydantic_settings",
        "pydantic-settings",
        "configuration",
        ("configuration", "validation"),
        "Settings management with Pydantic.",
    ),
    (
        "sqlalchemy",
        "sqlalchemy",
        "SQLAlchemy",
        "database",
        ("sql", "database", "orm"),
        "SQL toolkit and ORM.",
    ),
    (
        "alembic",
        "alembic",
        "alembic",
        "database",
        ("sql", "database", "migrations"),
        "Database migration tool for SQLAlchemy.",
    ),
    ("redis", "redis", "redis", "database", ("database", "cache"), "Redis client."),
    ("pymongo", "pymongo", "pymongo", "database", ("database", "mongodb"), "MongoDB client."),
    (
        "psycopg",
        "psycopg",
        "psycopg",
        "database",
        ("database", "postgresql"),
        "PostgreSQL adapter.",
    ),
    (
        "polars",
        "polars",
        "polars",
        "data",
        ("dataframes", "tabular-data"),
        "Columnar DataFrame library.",
    ),
    (
        "pyarrow",
        "pyarrow",
        "pyarrow",
        "data",
        ("columnar", "arrow", "data"),
        "Apache Arrow implementation for Python.",
    ),
    (
        "scipy",
        "scipy",
        "scipy",
        "science",
        ("scientific-computing", "numeric"),
        "Scientific computing algorithms.",
    ),
    ("sympy", "sympy", "sympy", "science", ("symbolic-math", "numeric"), "Symbolic mathematics."),
    (
        "matplotlib",
        "matplotlib",
        "matplotlib",
        "visualization",
        ("charts", "plotting"),
        "Static plotting and visualization.",
    ),
    (
        "seaborn",
        "seaborn",
        "seaborn",
        "visualization",
        ("statistics", "plotting"),
        "Statistical data visualization.",
    ),
    (
        "plotly",
        "plotly",
        "plotly",
        "visualization",
        ("interactive", "charts"),
        "Interactive data visualization.",
    ),
    (
        "bokeh",
        "bokeh",
        "bokeh",
        "visualization",
        ("interactive", "charts"),
        "Interactive browser-based visualization.",
    ),
    (
        "sklearn",
        "sklearn",
        "scikit-learn",
        "ml",
        ("machine-learning", "modeling"),
        "Machine learning tools.",
    ),
    (
        "torch",
        "torch",
        "torch",
        "ml",
        ("machine-learning", "deep-learning"),
        "Tensor and deep learning framework.",
    ),
    (
        "tensorflow",
        "tensorflow",
        "tensorflow",
        "ml",
        ("machine-learning", "deep-learning"),
        "Machine learning platform.",
    ),
    (
        "jax",
        "jax",
        "jax",
        "ml",
        ("machine-learning", "autodiff", "arrays"),
        "Array computing and automatic differentiation.",
    ),
    (
        "cupy",
        "cupy",
        "cupy-cuda12x",
        "ml",
        ("arrays", "gpu", "cuda"),
        "CUDA-enabled array computing with a NumPy-compatible interface.",
    ),
    (
        "keras",
        "keras",
        "keras",
        "ml",
        ("machine-learning", "deep-learning"),
        "High-level deep learning API.",
    ),
    (
        "xgboost",
        "xgboost",
        "xgboost",
        "ml",
        ("machine-learning", "boosting"),
        "Gradient-boosted decision trees.",
    ),
    (
        "lightgbm",
        "lightgbm",
        "lightgbm",
        "ml",
        ("machine-learning", "boosting"),
        "Gradient boosting framework.",
    ),
    (
        "catboost",
        "catboost",
        "catboost",
        "ml",
        ("machine-learning", "boosting"),
        "Gradient boosting with categorical features.",
    ),
    (
        "transformers",
        "transformers",
        "transformers",
        "ml",
        ("nlp", "models"),
        "Transformer models and pipelines.",
    ),
    (
        "datasets",
        "datasets",
        "datasets",
        "ml",
        ("datasets", "nlp"),
        "Machine learning dataset utilities.",
    ),
    (
        "tokenizers",
        "tokenizers",
        "tokenizers",
        "ml",
        ("nlp", "tokenization"),
        "Fast text tokenizers.",
    ),
    (
        "sentence_transformers",
        "sentence_transformers",
        "sentence-transformers",
        "ml",
        ("embeddings", "nlp"),
        "Sentence and text embeddings.",
    ),
    ("PIL", "PIL", "Pillow", "image", ("images", "imaging"), "Image loading and processing."),
    (
        "cv2",
        "cv2",
        "opencv-python",
        "image",
        ("images", "computer-vision"),
        "OpenCV computer vision APIs.",
    ),
    (
        "skimage",
        "skimage",
        "scikit-image",
        "image",
        ("images", "scientific-imaging"),
        "Image processing algorithms.",
    ),
    ("imageio", "imageio", "imageio", "image", ("images", "io"), "Image and video input/output."),
    ("librosa", "librosa", "librosa", "audio", ("audio", "analysis"), "Audio and music analysis."),
    (
        "soundfile",
        "soundfile",
        "soundfile",
        "audio",
        ("audio", "io"),
        "Audio file reading and writing.",
    ),
    ("openai", "openai", "openai", "ai", ("ai", "api"), "OpenAI API client."),
    ("anthropic", "anthropic", "anthropic", "ai", ("ai", "api"), "Anthropic API client."),
    ("boto3", "boto3", "boto3", "cloud", ("aws", "cloud"), "AWS SDK for Python."),
    (
        "gcs",
        "google.cloud.storage",
        "google-cloud-storage",
        "cloud",
        ("gcp", "cloud", "storage"),
        "Google Cloud Storage client.",
    ),
    (
        "azure_identity",
        "azure.identity",
        "azure-identity",
        "cloud",
        ("azure", "cloud", "identity"),
        "Azure identity credentials and authentication.",
    ),
    (
        "bs4",
        "bs4",
        "beautifulsoup4",
        "web",
        ("html", "parsing", "scraping"),
        "HTML and XML parsing.",
    ),
    ("lxml", "lxml", "lxml", "web", ("html", "xml", "parsing"), "Fast XML and HTML processing."),
    (
        "scrapy",
        "scrapy",
        "Scrapy",
        "web",
        ("scraping", "crawling"),
        "Web crawling and scraping framework.",
    ),
    (
        "selenium",
        "selenium",
        "selenium",
        "web",
        ("browser", "automation"),
        "Browser automation toolkit.",
    ),
    (
        "playwright",
        "playwright",
        "playwright",
        "web",
        ("browser", "automation"),
        "Browser automation toolkit.",
    ),
    (
        "yaml",
        "yaml",
        "PyYAML",
        "configuration",
        ("yaml", "serialization"),
        "YAML parsing and writing.",
    ),
    (
        "dotenv",
        "dotenv",
        "python-dotenv",
        "configuration",
        ("environment", "configuration"),
        "Load environment variables from files.",
    ),
    (
        "rich",
        "rich",
        "rich",
        "devtools",
        ("terminal", "formatting"),
        "Rich text and formatting for terminals.",
    ),
    (
        "typer",
        "typer",
        "typer",
        "devtools",
        ("cli", "arguments"),
        "CLI applications using Python type hints.",
    ),
    (
        "click",
        "click",
        "click",
        "devtools",
        ("cli", "arguments"),
        "Composable command-line interfaces.",
    ),
    (
        "pytest",
        "pytest",
        "pytest",
        "testing",
        ("testing", "test-runner"),
        "Python testing framework.",
    ),
    (
        "hypothesis",
        "hypothesis",
        "hypothesis",
        "testing",
        ("testing", "property-based"),
        "Property-based testing.",
    ),
    ("jinja2", "jinja2", "Jinja2", "template", ("templates", "text"), "Template rendering engine."),
    ("orjson", "orjson", "orjson", "data", ("json", "serialization"), "Fast JSON serialization."),
    (
        "dateutil",
        "dateutil",
        "python-dateutil",
        "dates",
        ("dates", "time"),
        "Extensions for date and time handling.",
    ),
)

_SPECS = (
    *_CORE_SPECS,
    *(
        _standard_library_spec(alias, module_name, category, tags, description)
        for alias, module_name, category, tags, description in _STANDARD_LIBRARY_MODULES
    ),
    *(
        _experimental_spec(alias, module_name, distribution, category, tags, description)
        for alias, module_name, distribution, category, tags, description in _EXPERIMENTAL_MODULES
        if alias not in {"httpx", "rich", "click"}
    ),
)

_RESERVED_NAMES = frozenset(
    {
        "capabilities",
        "catalog",
        "environment",
        "ecosystem",
        "performance",
        "migration",
        "policy",
        "lockfile",
        "__all__",
        "__builtins__",
        "__cached__",
        "__doc__",
        "__file__",
        "__loader__",
        "__name__",
        "__package__",
        "__path__",
        "__spec__",
        "plugins",
        "plugin_sdk",
        "security_audit",
    }
)

validate_registry(_SPECS, reserved_names=_RESERVED_NAMES)

INTEGRATIONS: Mapping[str, IntegrationSpec] = MappingProxyType(
    {spec.alias: spec for spec in _SPECS}
)
CATEGORIES = frozenset(spec.category for spec in _SPECS)


def validate_deprecated_aliases(
    aliases: Iterable[DeprecatedAlias],
    *,
    reserved_names: Collection[str] = (),
    current_aliases: Collection[str] | None = None,
    categories: Collection[str] | None = None,
) -> None:
    """Validate deprecation records and their replacement aliases."""
    issues: list[str] = []
    seen: set[str] = set()
    active_aliases = {
        unicodedata.normalize("NFKC", alias)
        for alias in (INTEGRATIONS if current_aliases is None else current_aliases)
    }
    active_categories = {
        unicodedata.normalize("NFKC", category)
        for category in (CATEGORIES if categories is None else categories)
    }
    normalized_reserved = {unicodedata.normalize("NFKC", name) for name in reserved_names}
    for position, record in enumerate(aliases):
        if not isinstance(record, DeprecatedAlias):
            issues.append(f"deprecated entry {position} is not a DeprecatedAlias")
            continue
        if not isinstance(record.alias, str):
            issues.append(f"deprecated entry {position} has a non-string alias")
            continue
        if (
            not record.alias.isidentifier()
            or not unicodedata.normalize("NFKC", record.alias).isidentifier()
            or unicodedata.normalize("NFKC", record.alias) != record.alias
            or record.alias.startswith("_")
            or unicodedata.normalize("NFKC", record.alias).startswith("_")
            or keyword.iskeyword(unicodedata.normalize("NFKC", record.alias))
        ):
            issues.append(f"deprecated alias {record.alias!r} is invalid")
        if record.alias in seen:
            issues.append(f"duplicate deprecated alias {record.alias!r}")
        seen.add(record.alias)
        normalized_alias = unicodedata.normalize("NFKC", record.alias)
        if normalized_alias in active_aliases or normalized_alias in active_categories:
            issues.append(f"deprecated alias {record.alias!r} conflicts with a current name")
        if normalized_alias in normalized_reserved:
            issues.append(f"deprecated alias {record.alias!r} conflicts with a reserved name")
        if (
            not isinstance(record.replacement_alias, str)
            or unicodedata.normalize("NFKC", record.replacement_alias) not in active_aliases
        ):
            issues.append(
                f"deprecated alias {record.alias!r} has unknown replacement "
                f"{record.replacement_alias!r}"
            )
        for name in ("deprecated_in", "migration_note"):
            value = getattr(record, name)
            if not isinstance(value, str) or not value.strip():
                issues.append(f"deprecated alias {record.alias!r} has invalid {name}")
        if record.removal_in is not None and (
            not isinstance(record.removal_in, str) or not record.removal_in.strip()
        ):
            issues.append(f"deprecated alias {record.alias!r} has invalid removal_in")
    if issues:
        raise RegistryValidationError(issues)


_DEPRECATED_ALIAS_RECORDS: tuple[DeprecatedAlias, ...] = ()
validate_deprecated_aliases(_DEPRECATED_ALIAS_RECORDS, reserved_names=_RESERVED_NAMES)
DEPRECATED_ALIASES: Mapping[str, DeprecatedAlias] = MappingProxyType(
    {record.alias: record for record in _DEPRECATED_ALIAS_RECORDS}
)
