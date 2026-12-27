import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import crossplane

from docksible import cli
from docksible.constants import SUPPORTED_ACTIONS
from docksible.docksible import Docksible


class TestNginxBodySizes(unittest.TestCase):

    def assert_sizes(self, path, maximum, buffer, server_count=1):
        # The generated file is included inside Nginx's http block.
        config = crossplane.parse(str(path), check_ctx=False)
        self.assertEqual(config['status'], 'ok', config['errors'])
        servers = config['config'][0]['parsed']
        self.assertEqual(len(servers), server_count)
        for server in servers:
            for name, size in [('client_max_body_size', maximum),
                               ('client_body_buffer_size', buffer)]:
                values = [item['args'] for item in server['block']
                          if item['directive'] == name]
                self.assertEqual(values, [[size]])


    def test_defaults_for_every_action(self):
        for action in SUPPORTED_ACTIONS:
            with self.subTest(action=action), TemporaryDirectory() as directory:
                app = Docksible('root', 'example.com', action,
                                private_data_dir=directory)
                app.nginx_conf_builder.write()
                path = Path(directory, 'templates', 'nginx.conf.j2')
                self.assert_sizes(path, '5m', '16k')


    def test_cli_overrides(self):
        with TemporaryDirectory() as directory:
            args = ['docksible', 'root@example.com', 'nginx',
                    '--private-data-dir', directory,
                    '--client-max-body-size', '1G',
                    '--client-body-buffer-size', '32768']
            # Generate the local files without installing or deploying anything.
            with patch('sys.argv', args), patch('sys.stdout', io.StringIO()), \
                    patch.object(Docksible, 'run', Docksible._build_ansible_files):
                cli.main()
            path = Path(directory, 'templates', 'nginx.conf.j2')
            self.assert_sizes(path, '1G', '32768')


    def test_unlimited_body_size_before_and_after_enabling_ssl(self):
        with TemporaryDirectory() as directory:
            app = Docksible('root', 'example.com', 'wordpress',
                            private_data_dir=directory, letsencrypt=True,
                            client_max_body_size=0, client_body_buffer_size='32K')
            app.nginx_conf_builder.write()
            templates = Path(directory, 'templates')
            self.assert_sizes(templates / 'nginx.conf.j2', '0', '32K')
            self.assert_sizes(templates / 'nginx-ssl.conf.j2', '0', '32K', 2)


    @patch('docksible.cli.Docksible')
    def test_rejects_invalid_sizes_from_cli_and_python(self, mock_app):
        for name, value in [('client_max_body_size', '5m; return 200'),
                            ('client_max_body_size', '-1'),
                            ('client_max_body_size', '9' * 30),
                            ('client_body_buffer_size', '1G')]:
            with self.subTest(name=name, value=value), TemporaryDirectory() as directory:
                flag = '--' + name.replace('_', '-')
                args = ['docksible', 'root@example.com', 'nginx', flag, value]
                with patch('sys.argv', args), patch('sys.stderr', io.StringIO()), \
                        self.assertRaises(SystemExit) as error:
                    cli.main()
                self.assertEqual(error.exception.code, 2)
                mock_app.assert_not_called()
                with self.assertRaises(ValueError):
                    Docksible('root', 'example.com', 'nginx',
                              private_data_dir=directory, **{name: value})
