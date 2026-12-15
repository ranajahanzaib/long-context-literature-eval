from __future__ import annotations

import argparse
import getpass
import json
import os
from contextlib import closing
from pathlib import Path

from .benchmark import BenchmarkStore, initialize_store
from .contracts import Split


def add_benchmark_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    for name, help_text in (
        ("bench-init", "initialize a private benchmark store"),
        ("bench-user", "add a benchmark account"),
        ("bench-register", "register a trusted acquisition manifest"),
        ("bench-generate", "generate provisional questions"),
        ("bench-list", "list accessible candidates"),
        ("bench-review", "interactively review candidates"),
        ("bench-freeze", "freeze approved questions"),
        ("bench-export", "export a frozen release"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument("--store", type=Path, required=True)
        command.add_argument("--user", required=True)
        if name == "bench-user":
            command.add_argument("--name", required=True)
            command.add_argument(
                "--role", choices=("developer", "curator"), required=True
            )
        elif name == "bench-register":
            command.add_argument("--manifest", type=Path, required=True)
        elif name == "bench-generate":
            command.add_argument("--manifest", type=Path, required=True)
            command.add_argument("--processed", type=Path, required=True)
            command.add_argument("--source", type=Path, required=True)
        elif name in ("bench-list", "bench-review"):
            command.add_argument("--split", choices=list(Split), required=True)
        elif name == "bench-freeze":
            command.add_argument("--release", required=True)
            command.add_argument(
                "--split", choices=list(Split), action="append", required=True
            )
        elif name == "bench-export":
            command.add_argument("--release", required=True)
            command.add_argument("--output", type=Path, required=True)


def _password(new: bool = False) -> str:
    key = "LIT_BENCHMARK_NEW_PASSWORD" if new else "LIT_BENCHMARK_PASSWORD"
    return os.environ.get(key) or getpass.getpass(
        "New password: " if new else "Password: "
    )


def run_benchmark(args: argparse.Namespace) -> None:
    if args.command == "bench-init":
        initialize_store(args.store, args.user, _password())
        return
    with closing(BenchmarkStore(args.store, args.user, _password())) as store:
        if args.command == "bench-user":
            store.add_user(args.name, _password(True), args.role)
        elif args.command == "bench-register":
            print(f"Registered {store.register_manifest(args.manifest)} books")
        elif args.command == "bench-generate":
            print(
                f"Generated {store.generate(args.processed, args.source, args.manifest)} candidates"
            )
        elif args.command == "bench-list":
            print(
                json.dumps(
                    store.list_candidates(Split(args.split)),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif args.command == "bench-review":
            for row in store.list_candidates(Split(args.split), pending_only=True):
                candidate = row["candidate"]
                if not isinstance(candidate, dict):
                    raise TypeError("invalid candidate")
                question = candidate["question"]
                print(f"\n{question['question_id']}  {question['question']}")
                print(f"Answer: {question['reference_answer']}")
                print(f"Evidence: {candidate['evidence_text']}")
                print(f"Validation: {candidate['issues']}")
                choice = input("[a]pprove, [r]eject, [s]kip, [q]uit: ").strip().lower()
                if choice == "q":
                    break
                if choice not in ("a", "r"):
                    continue
                reason = input("Rationale: ").strip()
                store.decide(
                    question["question_id"],
                    "approved" if choice == "a" else "rejected",
                    reason,
                )
        elif args.command == "bench-freeze":
            print(store.freeze(args.release, {Split(split) for split in args.split}))
        elif args.command == "bench-export":
            payload = (
                json.dumps(store.export(args.release), ensure_ascii=False, indent=2)
                + "\n"
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
        else:
            raise ValueError("unknown benchmark command")
