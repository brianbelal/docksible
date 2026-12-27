import sys
import tempfile
import unittest
from unittest.mock import patch
from docksible import cli
from docksible.docksible import Docksible


INSTALL_COMMAND = [
    'ansible-galaxy', 'collection', 'install', 'community.docker',
]


class TestGalaxy(unittest.TestCase):

    def _get_command(self, **kwargs):
        with tempfile.TemporaryDirectory() as private_data_dir:
            docksible = Docksible(
                user='user',
                host='localhost',
                action='setup-docker-compose',
                private_data_dir=private_data_dir,
                **kwargs
            )
            with patch('docksible.docksible.subprocess.run') as run:
                docksible._install_galaxy_dependencies()

        run.assert_called_once()
        return run.call_args.args[0]


    def test_no_force_by_default(self):
        self.assertEqual(self._get_command(), INSTALL_COMMAND)


    def test_force(self):
        self.assertEqual(
            self._get_command(force_galaxy=True),
            INSTALL_COMMAND + ['--force'],
        )


    def test_force_with_deps(self):
        self.assertEqual(
            self._get_command(force_galaxy_with_deps=True),
            INSTALL_COMMAND + ['--force-with-deps'],
        )


    def test_cli_flags(self):
        for flags, expected in [
            ([], (False, False)),
            (['--force-galaxy'], (True, False)),
            (['--force-galaxy-with-deps'], (False, True)),
        ]:
            argv = ['docksible', 'localhost', 'setup-docker-compose',
                    '--remote-sudo-password', 'password',
                    '--insecure-cli-password'] + flags
            with self.subTest(flags=flags), \
                    patch.object(sys, 'argv', argv), \
                    patch.object(cli, 'Docksible') as docksible:
                cli.main()
                kwargs = docksible.call_args.kwargs
                self.assertEqual(
                    (kwargs['force_galaxy'], kwargs['force_galaxy_with_deps']),
                    expected,
                )


if __name__ == '__main__':
    unittest.main()
