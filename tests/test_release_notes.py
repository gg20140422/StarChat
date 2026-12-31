import re
import tempfile
import unittest
from pathlib import Path

from package_release import RELEASE, ROOT, check_release_notes
from star_chat import __version__
from star_chat.blueprints import PRESETS


class ReleaseNotesTests(unittest.TestCase):
    def test_current_documents(self):
        check_release_notes(ROOT, RELEASE, __version__)
        intro = (ROOT / '发布介绍.md').read_text(encoding='utf-8')
        overview = intro.split('\n## 完整功能介绍\n', 1)[1]
        for preset in PRESETS.values():
            self.assertIn(preset.split('：')[0], overview)
        for label in ('Windows-x64', 'Source'):
            self.assertIn(f'StarChat-{__version__}-{label}.zip', overview)
        for name in ('发布介绍.md', '历代更新.md', 'README.md'):
            content = (ROOT / name).read_text(encoding='utf-8')
            for link in re.findall(r'\]\(([^)]+)\)', content):
                if '://' not in link and not link.startswith('#'):
                    self.assertTrue((ROOT / link.partition('#')[0]).is_file(), f'{name} → {link}')

    def test_version_rollover_and_invalid_notes(self):
        intro = '# Star Chat 2.10.0 发布｜新主题\n\n## 最新功能更新 · 2.10.0｜新主题\n\n说明\n\n## 完整功能介绍\n\n功能一览\n'
        history = '# Star Chat 历代更新\n\n## 2.9.0｜上版\n\n上版内容\n\n## 2.8.0｜更早\n\n更早内容\n'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / 'release'
            release.mkdir()
            (release / 'StarChat-2.9.0-Windows-x64.zip').touch()
            (release / 'StarChat-2.10.0-Source.zip').touch()

            def check(current, archived):
                (root / '发布介绍.md').write_text(current, encoding='utf-8')
                (root / '历代更新.md').write_text(archived, encoding='utf-8')
                check_release_notes(root, release, '2.10.0')

            check(intro, history)
            for invalid in (intro.replace('2.10.0', '2.9.0', 1), intro.replace('· 2.10.0', '· 2.9.0'),
                            intro.replace('说明', ''), intro.replace('功能一览', ''),
                            intro + '\n## 最新功能更新 · 2.9.0｜上版\n上版内容'):
                with self.subTest(intro=invalid), self.assertRaises(ValueError):
                    check(invalid, history)
            for invalid in (history.replace('2.9.0', '2.10.0'), history.replace('2.9.0', '2.11.0'),
                            history.replace('2.8.0', '2.9.0'), history.replace('上版内容', ''),
                            history.replace('2.8.0', '2.9.1'), history.replace('2.9.0', '2.9.1')):
                with self.subTest(history=invalid), self.assertRaises(ValueError):
                    check(intro, invalid)
