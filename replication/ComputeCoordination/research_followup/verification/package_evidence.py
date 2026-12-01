"""Create the research evidence ZIP from explicitly selected project paths."""

import argparse
import hashlib
from pathlib import Path
import zipfile


ROOT = Path(__file__).resolve().parents[2]
FOLLOWUP = "research_followup"
STUDIES = ("dispatch", "policy", "model", "native", "blinded_models", "interference", "trace_transfer",
           "wait_option", "azure_queue", "owner_priority", "figures", "verification")
ROOT_FILES = ("README.md", "reproduce.py", "reproduce_depth.py", "qwen_witness/.gitattributes",
              "paper/PAPER_FRAMEWORK_CN.md",
              f"{FOLLOWUP}/RESEARCH_NOTES_CN.md", f"{FOLLOWUP}/README_CN.md")
DRAFT_OPTIONAL_FILES = {f"{FOLLOWUP}/README_CN.md", "paper/PAPER_FRAMEWORK_CN.md"}
TREES = ("core", "deepseek_experiment", "depth_study", "qwen_witness",
         "supplements/mamubench", "verification", *(f"{FOLLOWUP}/{name}" for name in STUDIES))
ALLOWED_SUFFIXES = {".csv", ".json", ".jsonl", ".md", ".png", ".py", ".txt"}
ALLOWED_GZIP_SUFFIXES = (".csv.gz", ".jsonl.gz")
EXCLUDED_DIRECTORIES = {"__pycache__", "cache", "output", "reproduction"}
INTERFERENCE_FILES = {"PROTOCOL.md", "independent.py", "independent_results.json",
                      "independent_grid.py", "independent_grid_results.json"}


def selected_files(root, draft=False):
    paths = [root / name for name in ROOT_FILES
             if not (draft and name in DRAFT_OPTIONAL_FILES and not (root / name).is_file())]
    for tree in TREES:
        folder = root / tree
        if not folder.is_dir():
            if draft and folder in {root / FOLLOWUP / name for name in ("azure_queue", "owner_priority", "figures")}:
                continue
            raise FileNotFoundError(folder)
        for path in folder.rglob("*"):
            parts = path.relative_to(folder).parts
            if any(part.startswith(".") or part in EXCLUDED_DIRECTORIES for part in parts):
                continue
            if tree == f"{FOLLOWUP}/interference" and parts[0] not in INTERFERENCE_FILES:
                continue
            if path.name.startswith("AzureLLMInferenceTrace") or path.suffix == ".swf":
                continue
            figure_pdf = tree == f"{FOLLOWUP}/figures" and path.name == "coordination_diagnostics.pdf"
            if path.is_file() and (path.suffix in ALLOWED_SUFFIXES or path.name == "LICENSE"
                                   or path.name.endswith(ALLOWED_GZIP_SUFFIXES) or figure_pdf):
                if path.is_symlink() or not path.resolve().is_relative_to(root):
                    raise ValueError(f"Unexpected linked file: {path}")
                paths.append(path)
    for path in sorted(paths):
        if not path.is_file():
            raise FileNotFoundError(path)
        yield path


def write_zip(output, draft=False):
    checksums = []
    names = set()
    temporary = output.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in selected_files(ROOT, draft):
            name = path.relative_to(ROOT).as_posix()
            if name.casefold() in names:
                raise ValueError(f"Duplicate case-insensitive member: {name}")
            names.add(name.casefold())
            data = path.read_bytes()
            checksums.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
            info = zipfile.ZipInfo(f"ComputeCoordination/{name}", date_time=(2026, 12, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        info = zipfile.ZipInfo("ComputeCoordination/SHA256SUMS.txt", date_time=(2026, 12, 1, 0, 0, 0))
        info.external_attr = 0o100644 << 16
        archive.writestr(info, "".join(checksums), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(temporary) as archive:
        corrupt = archive.testzip()
        if corrupt:
            raise ValueError(f"Corrupt archive member: {corrupt}")
    temporary.replace(output)
    print(f"{len(names)} files plus SHA256SUMS.txt")
    print(f"{hashlib.sha256(output.read_bytes()).hexdigest()}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--draft", action="store_true", help="Allow packaging before the research overview and paper framework are ready")
    args = parser.parse_args()
    write_zip(args.output.resolve(), args.draft)
