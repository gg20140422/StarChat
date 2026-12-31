import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from build_layout import layout_for
from package_release import PREFIX, archive, copy_files, write_checksums


class BuildLayoutTests(unittest.TestCase):
    def test_workspace_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            for rel in ('Code', 'own', 'github/code', 'github/release'):
                (workspace / rel).mkdir(parents=True)
            result = layout_for(workspace / 'Code')
            self.assertEqual(result.source, workspace.resolve() / 'Code')
            self.assertEqual(result.binary, workspace / 'Code/.build/windows')
            self.assertEqual(result.downloads, workspace / 'github/release')
            self.assertEqual(result.source_archives, workspace / 'github/code/versions')
            self.assertEqual(result.repository, workspace / 'github/code')
            self.assertEqual(result.personal, workspace / 'own')

    def test_standalone_and_incomplete_workspace_use_local_release(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ('StarChat-2.3.0-Source', 'Code'):
                with self.subTest(name=name):
                    source = Path(directory) / name
                    result = layout_for(source)
                    self.assertEqual(result.source, source.resolve())
                    self.assertEqual(result.binary, source / 'release')
                    self.assertEqual(result.downloads, result.binary)
                    self.assertEqual(result.source_archives, result.binary)
                    self.assertIsNone(result.repository)
                    self.assertIsNone(result.personal)

    def test_package_copy_and_checksums_keep_personal_data_out(self):
        for managed in (False, True):
            with self.subTest(workspace=managed), tempfile.TemporaryDirectory() as directory:
                workspace = Path(directory)
                source = workspace / ('Code' if managed else '源码副本')
                source.mkdir()
                if managed:
                    for rel in ('own', 'github/code', 'github/release'):
                        (workspace / rel).mkdir(parents=True)
                layout = layout_for(source)
                layout.binary.mkdir(parents=True, exist_ok=True)
                (layout.binary / 'StarChat.exe').write_bytes(b'new application')
                (source / '使用说明.txt').write_text('说明与示例', encoding='utf-8')
                (source / '示例.txt').write_text('本机测试样例', encoding='utf-8')
                (source / 'private.txt').write_text('must stay local', encoding='utf-8')
                application = {
                    'StarChat.exe': layout.binary / 'StarChat.exe',
                    '使用说明.txt': source / '使用说明.txt',
                    'examples/示例.txt': source / '示例.txt',
                }
                personal = layout.personal or layout.binary
                data = personal / 'data/star.db'
                data.parent.mkdir(parents=True, exist_ok=True)
                data.write_bytes(b'existing personal database')
                copy_files(application, personal)
                self.assertEqual(data.read_bytes(), b'existing personal database')
                for rel, original in application.items():
                    self.assertEqual((personal / rel).read_bytes(), original.read_bytes())
                # Repeating synchronization also covers source == destination.
                copy_files(application, personal)

                windows = archive('Windows-x64', application, layout.downloads)
                sources = archive('Source', {'使用说明.txt': source / '使用说明.txt'},
                                  layout.source_archives)
                for package, contents in ((windows, application),
                                          (sources, {'使用说明.txt': source / '使用说明.txt'})):
                    with ZipFile(package) as result:
                        self.assertIsNone(result.testzip())
                        self.assertEqual(set(result.namelist()),
                                         {package.stem + '/' + rel for rel in contents})
                        for rel, original in contents.items():
                            self.assertEqual(result.read(package.stem + '/' + rel),
                                             original.read_bytes())
                self.assertEqual(windows.name, PREFIX + '-Windows-x64.zip')
                # Only explicitly selected files belong in a directory's checksum list.
                selected = [windows] if managed else [windows, sources]
                write_checksums(layout.downloads, selected)
                expected = ''.join(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' +
                                   path.name + '\n' for path in selected)
                self.assertEqual((layout.downloads / 'SHA256SUMS.txt').read_text(), expected)
                self.assertEqual(data.read_bytes(), b'existing personal database')


if __name__ == '__main__':
    unittest.main()
