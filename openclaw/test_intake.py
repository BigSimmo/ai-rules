"""Real offline conversion and bounded path/search regression checks; synthetic inputs only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from types import SimpleNamespace
import zipfile

import intake

BASE = Path(__file__).resolve().parent


class IntakeChecks(unittest.TestCase):
    """Portable fixtures. No installed converter required."""

    @contextmanager
    def mock_converter(self, directory, convert):
        marker = Path(directory) / "synthetic-converter"
        marker.touch()
        with patch.object(intake, "CONVERTER", marker), patch.object(intake.subprocess, "run", side_effect=convert) as run:
            yield run

    def test_failed_conversion_never_replaces_committed_output(self):
        with tempfile.TemporaryDirectory(prefix="failure-", dir=BASE) as directory:
            root = Path(directory) / "inbox"
            output = Path(directory) / "output"
            root.mkdir()
            source = root / "fixture.txt"
            source.write_text("initial", encoding="utf-8")
            args = SimpleNamespace(file=source.name)

            def convert(arguments, **kwargs):
                self.assertEqual(arguments[:3], [str(intake.CONVERTER), str(source), "-o"])
                Path(arguments[-1]).write_text("first generation", encoding="utf-8")
                return SimpleNamespace(returncode=0)

            def snapshot():
                return {p.name: p.read_bytes() for p in output.iterdir() if p.name != ".index.lock"}

            with self.mock_converter(directory, convert), patch("builtins.print"):
                intake.ingest(args, root, output)
            committed = snapshot()
            self.assertIn("index.json", committed)
            self.assertEqual(len(committed), 2)
            source.write_text("updated", encoding="utf-8")
            for failure in ("nonzero", "missing", "empty", "timeout", "source changed"):
                def fail_conversion(arguments, **kwargs):
                    if failure == "timeout":
                        raise subprocess.TimeoutExpired("fixture", 90)
                    if failure != "missing":
                        Path(arguments[-1]).write_text(" " if failure == "empty" else "partial", encoding="utf-8")
                    if failure == "source changed":
                        source.write_text("changed again", encoding="utf-8")
                    return SimpleNamespace(returncode=1 if failure == "nonzero" else 0)

                with self.subTest(failure=failure), self.mock_converter(directory, fail_conversion) as run:
                    error = subprocess.TimeoutExpired if failure == "timeout" else intake.IntakeError
                    with self.assertRaises(error):
                        intake.ingest(args, root, output)
                    run.assert_called_once()
                    self.assertEqual(snapshot(), committed)

    def test_concurrent_conversion_keeps_both_index_entries(self):
        with tempfile.TemporaryDirectory(prefix="concurrent-", dir=BASE) as directory:
            root = Path(directory) / "inbox"
            output = Path(directory) / "output"
            root.mkdir()
            (root / "first.txt").write_text("first fixture", encoding="utf-8")
            (root / "second.txt").write_text("second fixture", encoding="utf-8")
            start = Barrier(2)

            def convert(arguments, **kwargs):
                Path(arguments[-1]).write_text("synthetic conversion", encoding="utf-8")
                start.wait(timeout=10)
                return SimpleNamespace(returncode=0)

            def ingest(name):
                intake.ingest(SimpleNamespace(file=name), root, output)

            with self.mock_converter(directory, convert), ThreadPoolExecutor(2) as pool:
                list(pool.map(ingest, ("first.txt", "second.txt")))
            index = intake.read_index(output, root)
            self.assertEqual({entry["source"] for entry in index["documents"].values()}, {"first.txt", "second.txt"})

    def test_interrupted_publication_preserves_previous_searchable_generation(self):
        with tempfile.TemporaryDirectory(prefix="interrupted-", dir=BASE) as directory:
            root = Path(directory) / "inbox"
            output = Path(directory) / "output"
            root.mkdir()
            source = root / "example.txt"
            source.write_text("previous searchable generation", encoding="utf-8")

            def convert(arguments, **kwargs):
                Path(arguments[-1]).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
                return SimpleNamespace(returncode=0)

            def ingest():
                intake.ingest(SimpleNamespace(file=source.name), root, output)

            with self.mock_converter(directory, convert):
                ingest()
                previous = (output / "index.json").read_bytes()
                source.write_text("new searchable generation", encoding="utf-8")
                with patch.object(intake, "atomic_json", side_effect=OSError("interrupted")), self.assertRaises(OSError):
                    ingest()
                self.assertEqual((output / "index.json").read_bytes(), previous)
                self.assertEqual(list(output.glob("*.pending")), [])
                with patch("builtins.print") as emit:
                    intake.search(SimpleNamespace(query="previous searchable", limit=10), root, output, intake.read_index(output, root))
                self.assertTrue(json.loads(emit.call_args.args[0])["matches"][0]["source_changed"])
                replace = intake.os.replace

                def interrupt_publish(old, new):
                    if Path(old).suffix == ".pending":
                        raise OSError("interrupted after index commit")
                    return replace(old, new)

                with patch.object(intake.os, "replace", side_effect=interrupt_publish), self.assertRaises(OSError):
                    ingest()
                with patch("builtins.print") as emit:
                    intake.search(SimpleNamespace(query="new searchable", limit=10), root, output, intake.read_index(output, root))
                match = json.loads(emit.call_args.args[0])["matches"][0]
                self.assertFalse(match["source_changed"])
                self.assertEqual(Path(match["markdown"]).suffix, ".md")
                self.assertTrue(Path(match["markdown"]).is_file())
                ingest()
                self.assertEqual(list(output.glob("*.pending")), [])
                self.assertEqual(len(list(output.glob("*.md"))), 1)

    def test_missing_source_does_not_hide_other_search_results(self):
        with tempfile.TemporaryDirectory(prefix="missing-source-", dir=BASE) as directory:
            folder = Path(directory)
            inbox, output = folder / "inbox", folder / "converted"
            inbox.mkdir()
            output.mkdir()
            documents = {}
            for name in ("removed.txt", "retained.txt"):
                body = "Synthetic aurora engineering note for " + name
                (inbox / name).write_text(body, encoding="utf-8")
                key = hashlib.sha256(name.encode()).hexdigest()[:24]
                (output / (key + ".md")).write_bytes(body.encode())
                documents[key] = {"source": name, "sha256": hashlib.sha256((inbox / name).read_bytes()).hexdigest(),
                                  "markdown_sha256": hashlib.sha256(body.encode()).hexdigest(),
                                  "converted_at": "2026-11-10T12:00:00+00:00"}
            (output / "index.json").write_text(json.dumps({"schema": 1, "root": str(inbox.resolve()),
                                                         "documents": documents}), encoding="utf-8")
            (inbox / "removed.txt").unlink()
            result = subprocess.run([sys.executable, str(BASE / "intake.py"), "--root", str(inbox),
                                     "--output", str(output), "search", "aurora"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["missing_sources"], 1)
            self.assertEqual([match["source"] for match in report["matches"]], ["retained.txt"])
            self.assertEqual(report["missing_outputs"], 0)

    def test_malformed_manifest_is_refused_without_traceback_or_payload_writes(self):
        with tempfile.TemporaryDirectory(prefix="manifest-", dir=BASE) as directory:
            folder = Path(directory)
            inbox, output = folder / "inbox", folder / "converted"
            inbox.mkdir()
            output.mkdir()
            (inbox / "notes.txt").write_text("Synthetic engineering input", encoding="utf-8")
            key = hashlib.sha256(b"notes.txt").hexdigest()[:24]
            valid = {"source": "notes.txt", "sha256": "a" * 64, "markdown_sha256": "b" * 64,
                     "converted_at": "2026-11-10T12:00:00+00:00"}
            envelope = {"schema": 1, "root": str(inbox.resolve()), "documents": {key: valid}}
            malformed = [[], None, "DO_NOT_ECHO", {**envelope, "schema": True},
                         {**envelope, "root": []}, {**envelope, "documents": []}]
            for entry in [None, [], "DO_NOT_ECHO", {}, {**valid, "sha256": []},
                          {**valid, "sha256": "DO_NOT_ECHO"}, {**valid, "source": None},
                          {**valid, "source": "../DO_NOT_ECHO.txt"},
                          {**valid, "source": "/DO_NOT_ECHO.txt"},
                          {**valid, "source": "different.txt"},
                          {**valid, "converted_at": []}, {**valid, "converted_at": "invalid"}]:
                malformed.append({**envelope, "documents": {key: entry}})
            malformed.append({**envelope, "documents": {"bad-key": valid}})
            for value in malformed:
                for command in (["search", "input"], ["ingest", "--file", "notes.txt"]):
                    with self.subTest(value=value, command=command):
                        original = json.dumps(value)
                        (output / "index.json").write_text(original, encoding="utf-8")
                        result = subprocess.run([sys.executable, str(BASE / "intake.py"),
                                                 "--root", str(inbox), "--output", str(output), *command],
                                                capture_output=True, text=True)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn(result.stderr.strip(), {
                            "Index does not belong to this nominated root", "Invalid intake manifest entry",
                        })
                        self.assertNotIn("Traceback", result.stderr)
                        self.assertNotIn("DO_NOT_ECHO", result.stdout + result.stderr)
                        self.assertEqual(result.stdout, "")
                        self.assertEqual((output / "index.json").read_text(encoding="utf-8"), original)
                        self.assertEqual({path.name for path in output.iterdir()}, {"index.json", ".index.lock"})

    def test_dangling_reparse_is_rejected_before_resolution(self):
        # A dangling junction can report exists=False but still has reparse metadata.
        metadata = SimpleNamespace(st_file_attributes=0x400, st_mode=0o120777)
        with patch.object(intake.Path, "exists", return_value=False), \
                patch.object(intake.Path, "lstat", return_value=metadata), \
                patch.object(intake.Path, "resolve") as resolve:
            with self.assertRaisesRegex(intake.IntakeError, "Reparse points"):
                intake.safe_path(BASE / "synthetic-dangling-link")
            resolve.assert_not_called()


@unittest.skipUnless(intake.CONVERTER.is_file(), "Existing local MarkItDown executable is unavailable")
class InstalledConverterChecks(unittest.TestCase):
    """Run explicitly on a configured host or as part of the full module suite."""

    def test_real_concurrent_cli_imports_and_search(self):
        with tempfile.TemporaryDirectory(prefix="processes-", dir=BASE) as directory:
            root = Path(directory) / "inbox"
            output = Path(directory) / "output"
            root.mkdir()
            for name in ("alpha.txt", "beta.txt"):
                (root / name).write_text("synthetic concurrency receipt", encoding="utf-8")
            command = [sys.executable, "-B", str(BASE / "intake.py"), "--root", str(root), "--output", str(output)]
            with subprocess.Popen([*command, "ingest", "--file", "alpha.txt"], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as alpha, \
                    subprocess.Popen([*command, "ingest", "--file", "beta.txt"], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as beta:
                interim = subprocess.run([*command, "search", "concurrency"], capture_output=True, timeout=20)
                self.assertEqual(interim.returncode, 0, interim.stderr)
                for worker in (alpha, beta):
                    _, error = worker.communicate(timeout=30)
                    self.assertEqual(worker.returncode, 0, error)
            final = subprocess.run([*command, "search", "concurrency"], capture_output=True, timeout=20)
            self.assertEqual(final.returncode, 0, final.stderr)
            self.assertEqual({item["source"] for item in json.loads(final.stdout)["matches"]}, {"alpha.txt", "beta.txt"})

    def test_real_conversion_and_boundaries(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=BASE) as directory:
            folder = Path(directory)
            inbox, output = folder / "inbox", folder / "converted"
            inbox.mkdir()
            original = inbox / "deployment notes.txt"
            original.write_text("Synthetic engineering fixture: aurora cache bounded retries.\n", encoding="utf-8")
            before = hashlib.sha256(original.read_bytes()).hexdigest()

            def run(*arguments, ok=True):
                result = subprocess.run([sys.executable, str(BASE / "intake.py"), "--root", str(inbox),
                                         "--output", str(output), *arguments], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0 if ok else 2, result.stderr)
                return json.loads(result.stdout) if ok else result.stderr

            first = run("ingest", "--file", original.name)
            self.assertEqual(first["status"], "converted")
            target = Path(first["output"])
            stamp = target.stat().st_mtime_ns
            self.assertEqual(run("ingest", "--file", original.name)["status"], "unchanged")
            self.assertEqual(target.stat().st_mtime_ns, stamp)
            match = run("search", "aurora")["matches"][0]
            self.assertEqual(match["source"], original.name)
            self.assertIn("deployment%20notes.txt", match["source_uri"])
            self.assertFalse(match["source_changed"])
            self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), before)
            original.write_text("Synthetic engineering fixture: aurora updated cache.\n", encoding="utf-8")
            self.assertTrue(run("search", "aurora")["matches"][0]["source_changed"])
            updated = run("ingest", "--file", original.name)
            self.assertEqual(updated["status"], "converted")
            self.assertEqual(Path(updated["output"]), target)

            # Actual Word document ZIP, not a file with a misleading extension.
            with zipfile.ZipFile(inbox / "design.docx", "w") as archive:
                archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
                archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
                archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Synthetic nebula engineering design.</w:t></w:r></w:p></w:body></w:document>')
            run("ingest", "--file", "design.docx")
            self.assertTrue(run("search", "nebula")["matches"])
            (inbox / "notes.md").write_text("# Synthetic quasar engineering guide\n", encoding="utf-8")
            run("ingest", "--file", "notes.md")
            self.assertTrue(run("search", "quasar")["matches"])

            # Minimal valid text PDF with computed object offsets/xref.
            stream = b"BT /F1 12 Tf 50 700 Td (Synthetic pulsar engineering PDF.) Tj ET"
            objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
                       b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                       b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
                       b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
                       b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
            pdf, offsets = b"%PDF-1.4\n", [0]
            for number, body in enumerate(objects, 1):
                offsets.append(len(pdf))
                pdf += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"
            xref = len(pdf)
            pdf += b"xref\n0 6\n0000000000 65535 f \n"
            pdf += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
            pdf += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n"
            (inbox / "design.pdf").write_bytes(pdf)
            run("ingest", "--file", "design.pdf")
            self.assertTrue(run("search", "pulsar")["matches"])

            self.assertIn("relative", run("ingest", "--file", "../outside.txt", ok=False))
            self.assertIn("relative", run("ingest", "--file", str(original), ok=False))
            (inbox / "script.py").write_text("print('synthetic')")
            self.assertIn("Unsupported", run("ingest", "--file", "script.py", ok=False))
            (inbox / "credentials.txt").write_text("synthetic excluded filename")
            self.assertIn("sensitive filename", run("ingest", "--file", "credentials.txt", ok=False))
            with (inbox / "large.txt").open("wb") as handle:
                handle.truncate(20 * 1024 * 1024 + 1)
            self.assertIn("20 MiB", run("ingest", "--file", "large.txt", ok=False))
            target.write_text("external alteration", encoding="utf-8")
            self.assertIn("changed outside", run("search", "aurora", ok=False))
            run("ingest", "--file", original.name)
            self.assertTrue(run("search", "aurora")["matches"])
            (output / "index.json").write_text('{"schema": 1, "root": "wrong", "documents": {}}')
            self.assertIn("nominated root", run("search", "aurora", ok=False))
            print("Verified: TXT/DOCX/MD/PDF real offline conversion; source link/search; unchanged rerun; changed-source marker; path/type/size/sensitive-name/index/tamper refusal; source preserved.")


if __name__ == "__main__":
    unittest.main()
