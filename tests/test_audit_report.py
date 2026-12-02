"""Verify reproducible rendering and append-only changelog indexing."""
import copy
from contextlib import redirect_stdout
import io
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('asset_audit', ROOT / 'scripts/audit-assets.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditReportTests(unittest.TestCase):
    def test_render_legacy_and_versioned_report_without_mutating_input(self):
        legacy = {
            'version': '1.0.6', 'dateBeijing': '2026-12-02',
            'independentDiff': {'totalCurr': 0, 'counts': {}, 'added': [], 'removed': [], 'changed': []},
            'inlineDiff': {'totalCurr': 0, 'added': [], 'removed': []},
            'peIconsDiff': {'checked': False, 'diffs': []}, 'remote': None,
        }
        before = copy.deepcopy(legacy)
        self.assertIn('1.0.6', audit.render_changelog_md(legacy))
        self.assertEqual(before, legacy)
        fixture = json.loads((ROOT / 'schemas/update-report.fixtures.json').read_text())[1]
        report = dict(legacy, **fixture)
        first = audit.render_changelog_md(report)
        self.assertEqual(first, audit.render_changelog_md(json.loads(json.dumps(report))))
        self.assertIn('cdnContent', first)
        with self.assertRaises(ValueError):
            audit.render_changelog_md(dict(report, schemaVersion=9))

    def test_same_version_adds_a_row_without_removing_old_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'changelog').mkdir()
            index = root / 'changelog/README.md'
            old = '| 1.0.6 | [historical](cn-1.0.6.md) | preserved |\n'
            index.write_text(old)
            with patch.object(audit, 'ASSETS_ROOT', root):
                audit.update_changelog_readme('1.0.6', '2026-12-02', 'new sample', 'cn-1.0.6-new.md')
            text = index.read_text()
            self.assertIn(old, text)
            self.assertIn('cn-1.0.6-new.md', text)
            self.assertEqual(text.count('historical'), 1)

    def test_explicit_json_export_does_not_replace_permanent_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'data').mkdir()
            (root / 'data/files.json').write_text('{"files": []}')
            source_dir = root / 'data' / '\u6765\u6e90\u5feb\u7167'
            source_dir.mkdir()
            (source_dir / 'native-icons.json').write_text('{"icons": []}')
            (root / 'changelog').mkdir()
            (root / 'changelog/README.md').write_text('| 1.0.6 | [old](cn-1.0.6.md) | preserved |\n')
            frontend = root / 'frontend'
            frontend.mkdir()
            exported = root / 'temporary-export.json'
            argv = ['audit-assets.py', '--version', '1.0.6', '--frontend', str(frontend),
                    '--json-out', str(exported), '--write-changelog']
            with patch.object(audit, 'ASSETS_ROOT', root), patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()):
                audit.main()
            archived = list((root / 'changelog/reports').glob('*.json'))
            self.assertEqual(len(archived), 1)
            self.assertEqual(archived[0].read_bytes(), exported.read_bytes())
            report = json.loads(exported.read_text())
            markdown = list((root / 'changelog').glob('cn-*.md'))[0]
            self.assertEqual(markdown.read_text(), audit.render_changelog_md(report))
            self.assertIn('reports/' + archived[0].name, markdown.read_text())


if __name__ == '__main__':
    unittest.main()
