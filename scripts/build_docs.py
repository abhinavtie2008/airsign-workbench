"""Stage public sources for Zensical without changing the GitHub Markdown."""

import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/abhinavtie2008/airsign-workbench"
PAGES = ("README.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md")


def render(source: Path) -> str:
    def link(match: re.Match[str]) -> str:
        target = match[1]
        if target.startswith(("#", "https:", "http:", "mailto:")):
            return match[0]
        name, _, fragment = target.partition("#")
        path = (source.parent / name).resolve()
        relative = path.relative_to(ROOT).as_posix()
        if not path.exists():
            raise ValueError(f"Broken link in {source.name}: {relative}")
        if relative in PAGES or path.parent == ROOT / "docs":
            dest = "CLI.md" if relative == "README.md" else path.name
        else:
            kind = "tree" if path.is_dir() else "blob"
            dest = f"{REPO}/{kind}/main/{relative}"
        return "](" + dest + ("#" + fragment if fragment else "") + ")"

    return re.sub(r"\]\(([^)\s]+)\)", link, source.read_text(encoding="utf-8"))


def main() -> None:
    with TemporaryDirectory() as temp:
        stage = Path(temp)
        docs = stage / "docs"
        docs.mkdir()
        shutil.copyfile(ROOT / "zensical.toml", stage / "zensical.toml")
        config = tomllib.loads((stage / "zensical.toml").read_text())
        for entry in config["project"]["nav"]:
            value = next(iter(entry.values()))
            for page in [entry] if isinstance(value, str) else value:
                name = next(iter(page.values()))
                if Path(name).name != name or not name.endswith(".md"):
                    raise ValueError("Expected a single Markdown filename")
                original = "README.md" if name == "CLI.md" else name
                source = (
                    ROOT / original if original in PAGES else ROOT / "docs" / original
                )
                if source.is_symlink():
                    raise ValueError("Refusing linked pages")
                (docs / name).write_text(render(source), encoding="utf-8")
        for name in ("claude", "gate", "signed", "https"):
            trace = ROOT / "docs" / f"{name}-trial.txt"
            shutil.copyfile(trace, docs / trace.name)
        subprocess.run(
            ["zensical", "build", "--strict", "--clean"], cwd=stage, check=True
        )
        output = ROOT / "dist/site"
        if output.exists():
            shutil.rmtree(output)
        shutil.copytree(stage / "site", output)


if __name__ == "__main__":
    main()
