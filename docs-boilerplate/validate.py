"""Validate the master kit, a design interview, or an instantiated product."""
import argparse
import hashlib
import re
import tomllib
from pathlib import Path

KIT = Path(__file__).resolve().parent
SLOT = re.compile(r"\{\{([a-z_]+)\}\}")
IF = re.compile(r"<!-- if ([a-z_]+) -->")
SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
FINGERPRINT = re.compile(r"sha256:[0-9a-f]{64}")
RELEASE = re.compile(r"([A-Za-z ]+) ([1-9][0-9]*)(?:\.[0-9]+)*")
TYPES = {"text", "slug", "fingerprint", "text_list", "enum", "service_modes"}


def kit_fingerprint(kit):
    """Identify the copied snapshot independent of checkout path and text EOLs.

    :param kit: Root of the copied kit.
    :returns: SHA-256 digest prefixed with its algorithm name.
    :raises ValueError: If a kit entry is a symbolic link.
    """
    digest = hashlib.sha256()
    for file in sorted(kit.rglob("*"), key=lambda p: p.relative_to(kit).as_posix()):
        relative = file.relative_to(kit)
        if any(part in {".git", "__pycache__", ".pytest_cache"} for part in relative.parts):
            continue
        if file.suffix in {".pyc", ".pyo"}:
            continue
        require(not file.is_symlink(), file, "kit symlinks are not allowed")
        if not file.is_file():
            continue
        name = relative.as_posix().encode("utf-8")
        content = file.read_bytes()
        if file.suffix in {".md", ".toml", ".py"} or file.name == ".gitattributes":
            content = content.replace(b"\r\n", b"\n")
        for value in (name, content):
            digest.update(len(value).to_bytes(8, "big"))
            digest.update(value)
    return "sha256:" + digest.hexdigest()


def require(condition, location, message):
    """Raise a located validation error when a contract fails.

    :param condition: Predicate that must hold.
    :param location: File, line or registry key to show the operator.
    :param message: Explanation of the failed contract.
    :raises ValueError: If the condition is false."""
    if not condition:
        raise ValueError(f"{location}: {message}")


def read_toml(path):
    """Read a UTF-8 TOML document.

    :param path: Input file.
    :returns: Parsed tables.
    :raises ValueError: If TOML syntax is invalid.
    :raises OSError: If the file cannot be read."""
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def safe_path(value, key):
    """Validate a kit-relative output path.

    :param value: Candidate registry path.
    :param key: Registry entry to identify in errors.
    :returns: The original validated path.
    :raises ValueError: For absolute paths, traversal or empty components."""
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_./-]+", value)
            and all(part not in {"", ".", ".."} for part in value.split("/")),
            key, "expected a relative file path")
    return value


def strings(value):
    """Check a TOML array before using it as a list of names.

    :param value: Parsed TOML value.
    :returns: True for a list containing only strings, including an empty list."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def check_template(registry, template):
    """Compile profile text into guarded lines.

    :param registry: Field and guard definitions from the kit.
    :param template: UTF-8 source with its local glossary.
    :returns: Ordered pairs of optional guard name and source line.
    :raises ValueError: For invalid fields, missing glossary entries or inconsistent guard scopes."""
    blocks = []
    guard = None
    used = set()
    fields = registry["fields"]
    guards = registry["guards"]
    header, marker, body = template.partition("\n-->\n")
    require(header.startswith("<!--\n") and marker, registry["profile_template"], "missing opening template glossary")
    for field in SLOT.findall(body):
        require(re.search(rf"^{field}: \S", header, re.MULTILINE), registry["profile_template"], f"missing glossary entry for {field}")
    for number, line in enumerate(body.splitlines(), header.count("\n") + 3):
        where = f"{registry['profile_template']}:{number}"
        opening = IF.fullmatch(line)
        if opening:
            key = opening[1]
            require(guard is None and key in guards, where, f"invalid or nested guard {key}")
            guard = key
            used.add(key)
        elif line == "<!-- end -->":
            require(guard is not None, where, "unmatched guard end")
            guard = None
        else:
            rest = SLOT.sub("", line)
            require(not any(token in rest for token in ("{{", "}}", "<!-- if", "<!-- end")),
                    where, "invalid placeholder or guard syntax")
            for key in SLOT.findall(line):
                require(key in fields, where, f"unknown field {key}")
                owner = fields[key].get("when")
                if owner:
                    source = guards.get(guard, {}).get("source")
                    require(source == owner or fields.get(source, {}).get("when") == owner,
                            where, f"{key} requires guard for {owner}")
            blocks.append((guard, line))
    require(guard is None, registry["profile_template"], f"unclosed guard {guard}")
    require(used == guards.keys(), registry["profile_template"],
            f"unreferenced guards {sorted(guards.keys() - used)}")
    return blocks


def load_master(kit):
    """Load and cross-check the kit registry and its profile template.

    :param kit: Directory containing boilerplate.toml.
    :returns: Registry and compiled profile lines.
    :raises ValueError: For unsupported schema or inconsistent definitions."""
    path = kit / "boilerplate.toml"
    r = read_toml(path)
    require(r.get("schema") == 2, path, "unsupported schema")
    for key in ("features", "fields", "guards", "constraints", "documents"):
        require(isinstance(r.get(key), dict), path, f"missing table {key}")
    require(strings(r.get("kit_files")) and r["kit_files"], path, "missing copied-kit file inventory")
    for name in r["kit_files"]:
        entry = kit / safe_path(name, "kit_files")
        require(entry.is_file(), entry, "incomplete kit copy: restore this file from the same kit revision")
    fields, features, guards = r["fields"], r["features"], r["guards"]
    floors = fields.get("target_releases", {}).get("minimum_major")
    require(isinstance(floors, dict) and set(floors) == {"RHEL", "CentOS Stream", "Fedora Server"}
            and all(type(major) is int and major > 0 for major in floors.values()), path, "invalid host release floors")
    require(not fields.keys() & features.keys(), path, "overlapping feature and field names")
    for key, spec in fields.items():
        require(spec["type"] in TYPES, key, "unknown field type")
        require("when" not in spec or spec["when"] in features, key, "unknown feature guard")
        if spec["type"] in {"enum", "service_modes"}:
            require(strings(spec.get("choices")) and spec["choices"]
                    and len(set(spec["choices"])) == len(spec["choices"]), key, "invalid choices")
    for key, spec in guards.items():
        source = spec["source"]
        if source in features:
            require("equals" not in spec, key, "boolean feature guard takes no equals value")
        else:
            require(source in fields and "equals" in spec
                    and spec["equals"] in fields[source].get("choices", []),
                    key, f"invalid guard for {source}")
    dependencies = {key: spec["requires"] for key, spec in features.items()}
    require(r["constraints"].keys() <= guards.keys(), path, "unknown constraint guard")
    for key, deps in [*dependencies.items(), *r["constraints"].items()]:
        require(strings(deps) and set(deps) <= features.keys(), key, "unknown feature dependency")
    agents = kit / safe_path(r["agents_template"], "agents_template")
    require(agents.is_file() and agents.read_text(encoding="utf-8").strip(), agents, "missing or empty agent instructions template")
    safe_path(r["profile_template"], "profile_template")
    files = [safe_path(r["profile_output"], "profile_output")]
    require(strings(r["core_documents"]), path, "invalid core_documents")
    files.extend(safe_path(p, "core_documents") for p in r["core_documents"])
    for key, spec in r["documents"].items():
        require(spec["guard"] in guards, key, "unknown document guard")
        files.append(safe_path(spec["path"], key))
    require(len(set(files)) == len(files), path, "duplicate output path")
    template = (kit / r["profile_template"]).read_text(encoding="utf-8")
    return r, check_template(r, template)


def clean_text(value):
    """Check a scalar before inserting it into the profile.

    :param value: Untrusted selection value.
    :returns: True for nonempty printable text without template openers or surrounding whitespace."""
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and (
        all(c.isprintable() for c in value) and "{{" not in value and "<!--" not in value)


def valid_value(spec, value):
    """Check one selection against its registry type.

    :param spec: Field definition including any allowed choices.
    :param value: Parsed operator selection.
    :returns: A truthy result if the value has the required form."""
    kind = spec["type"]
    if kind == "text_list":
        return isinstance(value, list) and bool(value) and all(clean_text(v) for v in value)
    if kind == "service_modes":
        return isinstance(value, dict) and bool(value) and all(
            SLUG.fullmatch(k) and v in spec["choices"] for k, v in value.items())
    if not clean_text(value):
        return False
    if kind == "fingerprint":
        return FINGERPRINT.fullmatch(value)
    if kind == "slug":
        return SLUG.fullmatch(value)
    if kind == "enum":
        return value in spec["choices"]
    return kind == "text"


def select(r, data, path):
    """Validate a complete interview against the executing copy of the kit.

    :param r: Loaded registry.
    :param data: Parsed selection tables.
    :param path: Selection filename for diagnostics.
    :returns: Validated values and active guard names.
    :raises ValueError: For invalid choices, dependencies, releases or kit identity."""
    require(set(data) == {"features", "values"}, path, "expected [features] and [values]")
    features, values = data["features"], data["values"]
    require(isinstance(features, dict) and isinstance(values, dict), path, "expected tables")
    for key, spec in r["features"].items():
        require(type(features.get(key)) is bool, path, f"features.{key} needs an explicit boolean")
        if features[key]:
            for dep in spec["requires"]:
                require(features.get(dep) is True, path, f"features.{key} requires {dep}")
    require(features.keys() <= r["features"].keys(), path,
            f"unknown features {sorted(features.keys() - r['features'].keys())}")
    for key, spec in r["fields"].items():
        active = "when" not in spec or features[spec["when"]]
        require((key in values) == active, path, f"values.{key} is {'required' if active else 'inactive'}")
        if active:
            require(valid_value(spec, values[key]), path, f"invalid values.{key} ({spec['type']})")
    require(values.keys() <= r["fields"].keys(), path,
            f"unknown values {sorted(values.keys() - r['fields'].keys())}")
    require(len(values["service_id"]) <= 31, path, "service_id exceeds 31 characters")
    require(values["service_id"] != "root", path, "service_id must name a dedicated non-root account")
    floors = r["fields"]["target_releases"]["minimum_major"]
    for release in values["target_releases"]:
        match = RELEASE.fullmatch(release)
        require(match and match[1] in floors and int(match[2]) >= floors[match[1]], path,
                f"unsupported target release {release!r}; minimum major versions: {floors}")
    require(values["master_fingerprint"] == kit_fingerprint(KIT), path,
            "master_fingerprint does not match the copied kit; review changes before updating provenance")
    if "broker_modes" in values:
        require(values["service_id"] in values["broker_modes"], path,
                "values.broker_modes must include values.service_id")
    active_guards = set()
    for key, spec in r["guards"].items():
        source = spec["source"]
        value = values.get(source)
        if source in features:
            active = features[source]
        elif isinstance(value, dict):
            active = spec["equals"] in value.values()
        else:
            active = value == spec["equals"]
        if active:
            active_guards.add(key)
            for dep in r["constraints"].get(key, []):
                require(features[dep], path, f"{key} requires features.{dep}")
    return values, active_guards


def format_value(value):
    """Format a validated field for insertion into a profile.

    :param value: Scalar text, ordered list or service-mode mapping.
    :returns: Text with stable ordering for mapping entries."""
    if isinstance(value, list):
        return ", ".join(value)
    if isinstance(value, dict):
        return ", ".join(f"{k}={value[k]}" for k in sorted(value))
    return value


def profile_text(blocks, values, guards):
    """Render the canonical product profile.

    :param blocks: Compiled template lines.
    :param values: Validated selection values.
    :param guards: Names of active guards.
    :returns: Profile text with substitutions applied and outer whitespace removed."""
    return "\n".join(SLOT.sub(lambda m: format_value(values[m[1]]), line)
                     for guard, line in blocks if guard is None or guard in guards).strip()


def check_uninstall_runbook(root):
    """Check the presence of manual shell steps and the two documented entry points.

    :param root: Generated product directory containing README.md and docs/.
    :raises ValueError: If a command block or required relative link is missing.
    """
    guide = root / "docs/UNINSTALL.md"
    content = guide.read_text(encoding="utf-8")
    # Inspect Markdown as text. Product validation must never execute teardown commands.
    fence = r"^ {0,3}(?P<fence>`{3,}|~{3,})(?:bash|sh)[ \t]*\n(?P<body>.*?)^ {0,3}(?P=fence)[ \t]*$"
    bodies = (block["body"] for block in re.finditer(fence, content, re.MULTILINE | re.DOTALL))
    require(any(line.strip() and not line.lstrip().startswith("#")
                for body in bodies for line in body.splitlines()), guide, "missing manual shell commands in a bash or sh fence")
    for source, target in ((root / "README.md", "docs/UNINSTALL.md"), (root / "docs/OPERATIONS.md", "UNINSTALL.md")):
        link = rf"\[[^\]\n]+\]\((?:\./)?{re.escape(target)}(?:#[^\s)]*)?\)"
        require(re.search(link, source.read_text(encoding="utf-8")), source, f"missing relative link to {target}")


def check_product(root, r, blocks, values, guards):
    """Check required product documents against a validated selection.

    :param root: Product checkout.
    :param r: Kit registry.
    :param blocks: Compiled profile lines.
    :param values: Validated selection values.
    :param guards: Active document and profile guards.
    :raises ValueError: For missing, stale or inconsistent generated documentation."""
    required = [*r["core_documents"], r["profile_output"]]
    for spec in r["documents"].values():
        if spec["guard"] in guards:
            required.append(spec["path"])
        else:
            require(not (root / spec["path"]).exists(), spec["path"], f"inactive guard {spec['guard']}")
    for name in required:
        file = root / name
        require(file.is_file() and file.read_text(encoding="utf-8").strip(), file, "missing or empty")
    check_uninstall_runbook(root)
    agents = root / "AGENTS.md"
    baseline = (KIT / r["agents_template"]).read_text(encoding="utf-8").rstrip("\n").splitlines()
    actual_lines = agents.read_text(encoding="utf-8").splitlines()
    require(actual_lines[:len(baseline)] == baseline, agents,
            "copy the complete agent instructions template before project-specific rules")
    require("\n".join(baseline) not in "\n".join(actual_lines[len(baseline):]), agents,
            "duplicate agent instructions template: keep one copy before local instructions")
    profile = root / r["profile_output"]
    expected = profile_text(blocks, values, guards)
    actual = profile.read_text(encoding="utf-8").strip()
    if expected != actual:
        lines = actual.splitlines()
        index = next((i for i, line in enumerate(expected.splitlines())
                      if i >= len(lines) or lines[i] != line), len(expected.splitlines()))
        raise ValueError(f"{profile}:{index + 1}: inconsistent with selected values or guards")
    decisions = root / "docs/DECISIONS.md"
    require(re.search(r"(?<![0-9a-f])" + values["master_fingerprint"] + r"(?![0-9a-f])",
                      decisions.read_text(encoding="utf-8")), decisions, "missing values.master_fingerprint")
    for file in [root / "README.md", root / "AGENTS.md", *(root / "docs").rglob("*.md")]:
        content = file.read_text(encoding="utf-8")
        require(not re.search(r"\{\{[a-z_]+\}\}|<!--\s*(if\s|end\s*-->)", content),
                file, "unresolved placeholder or guard")


def main():
    """Validate the kit or the selected CLI input. Print results to stdout and return a nonzero process status for invalid input."""
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--fingerprint", action="store_true", help="print copied-kit SHA-256 provenance")
    group.add_argument("--selections", type=Path, help="validate an interview TOML file")
    group.add_argument("--product", type=Path, help="validate selections and product documents")
    args = parser.parse_args()
    try:
        registry, blocks = load_master(KIT)
        if args.fingerprint:
            print(kit_fingerprint(KIT))
            return
        path = args.product / "docs/selected.toml" if args.product else args.selections
        if path:
            values, guards = select(registry, read_toml(path), path)
            if args.product:
                product_kit = args.product / "docs-boilerplate"
                require(product_kit.is_dir() and kit_fingerprint(product_kit) == values["master_fingerprint"],
                        product_kit, "missing or mismatched product kit copy")
                check_product(args.product, registry, blocks, values, guards)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Validation failed: {exc}\n")
    print("Validation passed.")


if __name__ == "__main__":
    main()
