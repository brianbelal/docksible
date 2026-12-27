"""Offline tests for the configurable Nginx client body size directives.

They only render files into temporary directories (and mock out the
Ansible runner for the CLI tests), so no remote host, Docker or Ansible
is needed.
"""
import io
import os
import sys
import tempfile
import types
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from unittest import mock

import crossplane

# ansible-runner (imported by docksible.docksible and docksible.cli) only
# works on Unix. These tests never run Ansible, so on platforms where the
# real package cannot be imported, a stub module is registered instead.
try:
    import ansible_runner  # noqa: F401
except ImportError:
    ansible_runner = types.ModuleType('ansible_runner')
    ansible_runner_interface = types.ModuleType('ansible_runner.interface')
    ansible_runner_interface.run = mock.MagicMock()
    ansible_runner.interface = ansible_runner_interface
    sys.modules['ansible_runner'] = ansible_runner
    sys.modules['ansible_runner.interface'] = ansible_runner_interface

from docksible import cli
from docksible.arg_validator import ArgValidator
from docksible.constants import (
    DEFAULT_CLIENT_BODY_BUFFER_SIZE,
    DEFAULT_CLIENT_MAX_BODY_SIZE,
)
from docksible.docksible import Docksible
from docksible.file_builder.nginx_conf_builder import NginxConfBuilder


ALL_ACTIONS = [
    'setup-docker-compose',
    'nginx',
    'wordpress',
    'joomla',
    'redmine',
    'custom-app',
]

EXPECTED_NGINX_CONF = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    'expected-nginx.conf',
)


def server_blocks(nginx_conf_path):
    """Returns the parsed `server` blocks of a generated Nginx config."""
    # The generated file only holds the `server` block(s); it is included
    # from inside the `http` block by the webserver's main nginx.conf, so
    # the http context is checked by Nginx itself, not by crossplane here.
    result = crossplane.parse(
        nginx_conf_path,
        check_ctx=False,
        check_args=False,
    )
    assert result['status'] == 'ok', result['errors']
    return [
        item for item in result['config'][0]['parsed']
        if item['directive'] == 'server'
    ]


def directive_args(block, directive):
    """Returns the args of every occurrence of `directive` in `block`."""
    return [
        item.get('args', [])
        for item in block
        if item['directive'] == directive
    ]


def server_listening_on(servers, port):
    """Returns the block of the server that has a `listen <port>` line."""
    for server in servers:
        for item in server['block']:
            if item['directive'] == 'listen' \
                    and port in item.get('args', []):
                return server['block']
    raise AssertionError('Found no server listening on {}'.format(port))


class NginxConfBuilderBodySizeTestCase(unittest.TestCase):

    def setUp(self):
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        self.private_data_dir = tmp_dir.name
        os.makedirs(os.path.join(self.private_data_dir, 'templates'))

    def build(self, action, letsencrypt=False, **kwargs):
        builder = NginxConfBuilder(self.private_data_dir, action, **kwargs)
        builder.set_action(action)
        builder.set_letsencrypt(letsencrypt)
        builder.write()
        return builder

    def generated(self, filename='nginx.conf.j2'):
        return os.path.join(self.private_data_dir, 'templates', filename)

    def assert_body_sizes(self, server_block, max_body_size, buffer_size):
        self.assertEqual(
            directive_args(server_block, 'client_max_body_size'),
            [[max_body_size]],
        )
        self.assertEqual(
            directive_args(server_block, 'client_body_buffer_size'),
            [[buffer_size]],
        )

    def test_defaults_are_5m_and_16k(self):
        self.assertEqual(DEFAULT_CLIENT_MAX_BODY_SIZE, '5m')
        self.assertEqual(DEFAULT_CLIENT_BODY_BUFFER_SIZE, '16k')

    def test_defaults_are_rendered_for_every_action(self):
        for action in ALL_ACTIONS:
            with self.subTest(action=action):
                self.build(action)
                servers = server_blocks(self.generated())
                self.assertEqual(len(servers), 1)
                self.assert_body_sizes(servers[0]['block'], '5m', '16k')

    def test_custom_sizes_are_rendered_for_every_action(self):
        for action in ALL_ACTIONS:
            with self.subTest(action=action):
                self.build(
                    action,
                    client_max_body_size='100m',
                    client_body_buffer_size='64k',
                )
                servers = server_blocks(self.generated())
                self.assertEqual(len(servers), 1)
                self.assert_body_sizes(servers[0]['block'], '100m', '64k')

    def test_ssl_configs_get_the_same_directives(self):
        for action in ALL_ACTIONS:
            with self.subTest(action=action):
                self.build(action, letsencrypt=True)

                # Plain HTTP config, deployed before the certificate exists.
                plain_servers = server_blocks(self.generated())
                self.assertEqual(len(plain_servers), 1)
                self.assert_body_sizes(plain_servers[0]['block'], '5m', '16k')

                # SSL config: the port 80 redirect server stays untouched,
                # the HTTPS server gets the directives.
                ssl_servers = server_blocks(self.generated('nginx-ssl.conf.j2'))
                self.assertEqual(len(ssl_servers), 2)
                redirect_block = server_listening_on(ssl_servers, '80')
                https_block = server_listening_on(ssl_servers, '443')
                self.assertEqual(
                    directive_args(redirect_block, 'client_max_body_size'), [])
                self.assertEqual(
                    directive_args(redirect_block, 'client_body_buffer_size'), [])
                self.assert_body_sizes(https_block, '5m', '16k')

    def test_custom_sizes_are_rendered_in_ssl_configs(self):
        for action in ALL_ACTIONS:
            with self.subTest(action=action):
                self.build(
                    action,
                    letsencrypt=True,
                    client_max_body_size='250M',
                    client_body_buffer_size='32K',
                )
                plain_servers = server_blocks(self.generated())
                self.assert_body_sizes(
                    plain_servers[0]['block'], '250M', '32K')
                ssl_servers = server_blocks(self.generated('nginx-ssl.conf.j2'))
                https_block = server_listening_on(ssl_servers, '443')
                self.assert_body_sizes(https_block, '250M', '32K')

    def test_setters_update_values_and_repeated_write_does_not_duplicate(self):
        builder = NginxConfBuilder(self.private_data_dir, 'redmine')
        builder.set_action('redmine')
        builder.write()

        builder.set_client_max_body_size('1g')
        builder.set_client_body_buffer_size('128k')
        builder.write()
        builder.write()

        servers = server_blocks(self.generated())
        self.assertEqual(len(servers), 1)
        self.assert_body_sizes(servers[0]['block'], '1g', '128k')

    def test_none_falls_back_to_defaults(self):
        self.build(
            'nginx',
            client_max_body_size=None,
            client_body_buffer_size=None,
        )
        servers = server_blocks(self.generated())
        self.assert_body_sizes(servers[0]['block'], '5m', '16k')

    def test_wordpress_xmlrpc_block_is_kept(self):
        self.build('wordpress')
        servers = server_blocks(self.generated())
        self.assertEqual(len(servers), 1)
        server_block = servers[0]['block']
        self.assert_body_sizes(server_block, '5m', '16k')
        xmlrpc_locations = [
            item for item in server_block
            if item['directive'] == 'location'
            and item.get('args') == ['/xmlrpc.php']
        ]
        self.assertEqual(len(xmlrpc_locations), 1)
        self.assertEqual(
            [
                (inner['directive'], inner.get('args'))
                for inner in xmlrpc_locations[0]['block']
            ],
            [('deny', ['all']), ('access_log', ['off'])],
        )

    def test_nginx_action_output_matches_expected_fixture(self):
        # Same assertion as test_docksible.TestDocksible.test_nginx_conf_builder,
        # runnable without a remote host.
        self.build('nginx')
        with open(EXPECTED_NGINX_CONF, 'r', encoding='utf-8') as f1, \
                open(self.generated(), 'r', encoding='utf-8') as f2:
            self.assertEqual(
                f1.read().strip().replace('\r\n', '\n'),
                f2.read().strip().replace('\r\n', '\n'),
            )


class DocksibleBodySizePlumbingTestCase(unittest.TestCase):

    def setUp(self):
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        self.private_data_dir = os.path.join(tmp_dir.name, 'private-data')

    def make(self, **kwargs):
        params = dict(
            user='deploy',
            host='example.com',
            action='custom-app',
            private_data_dir=self.private_data_dir,
            database_root_password='rootpassword',
            database_username='dbuser',
            database_password='dbpassword',
            database_name='custom_db',
            app_image='docker-hub-user/example-app:latest',
            app_name='example',
            admin_password='adminpassword',
        )
        params.update(kwargs)
        return Docksible(**params)

    def generated(self, filename='nginx.conf.j2'):
        return os.path.join(self.private_data_dir, 'templates', filename)

    def assert_body_sizes(self, server_block, max_body_size, buffer_size):
        self.assertEqual(
            directive_args(server_block, 'client_max_body_size'),
            [[max_body_size]],
        )
        self.assertEqual(
            directive_args(server_block, 'client_body_buffer_size'),
            [[buffer_size]],
        )

    def test_defaults_reach_the_generated_config(self):
        docksible = self.make()
        self.assertEqual(docksible.client_max_body_size, '5m')
        self.assertEqual(docksible.client_body_buffer_size, '16k')
        docksible._build_ansible_files()
        servers = server_blocks(self.generated())
        self.assert_body_sizes(servers[0]['block'], '5m', '16k')

    def test_custom_sizes_reach_both_generated_configs(self):
        docksible = self.make(
            letsencrypt=True,
            domain='example.com',
            email='me@me.me',
            test_cert=True,
            client_max_body_size='200m',
            client_body_buffer_size='64k',
        )
        self.assertEqual(docksible.client_max_body_size, '200m')
        self.assertEqual(docksible.client_body_buffer_size, '64k')
        docksible._build_ansible_files()

        plain_servers = server_blocks(self.generated())
        self.assert_body_sizes(plain_servers[0]['block'], '200m', '64k')

        ssl_servers = server_blocks(self.generated('nginx-ssl.conf.j2'))
        https_block = server_listening_on(ssl_servers, '443')
        self.assert_body_sizes(https_block, '200m', '64k')

    def test_setters_update_the_generated_config(self):
        docksible = self.make()
        docksible.set_client_max_body_size('2g')
        docksible.set_client_body_buffer_size('256k')
        docksible._build_ansible_files()
        servers = server_blocks(self.generated())
        self.assert_body_sizes(servers[0]['block'], '2g', '256k')


class CliBodySizeArgsTestCase(unittest.TestCase):

    BASE_ARGV = [
        'docksible', 'user@example.com', 'wordpress',
        '--insecure-cli-password',
        '--database-root-password', 'rootpassword',
        '--database-password', 'dbpassword123',
        '--admin-password', 'adminpassword',
        '--database-name', 'wordpress',
        '--database-username', 'dbuser',
        '--database-table-prefix', 'wp_',
        '--site-title', 'My Site',
        '--admin-username', 'admin',
        '--admin-email', 'me@me.me',
        '--wordpress-locale', 'en_US',
    ]

    def run_cli(self, extra_argv):
        fake_docksible = mock.MagicMock()
        fake_docksible.return_value.run.return_value = 0
        argv = self.BASE_ARGV + list(extra_argv)
        stdout = io.StringIO()
        with mock.patch.object(sys, 'argv', argv), \
                mock.patch.object(cli, 'Docksible', fake_docksible), \
                redirect_stdout(stdout):
            result = cli.main()
        return result, fake_docksible, stdout.getvalue()

    def test_defaults_are_passed_to_docksible(self):
        result, fake_docksible, _ = self.run_cli([])
        self.assertEqual(result, 0)
        fake_docksible.assert_called_once()
        kwargs = fake_docksible.call_args.kwargs
        self.assertEqual(kwargs['client_max_body_size'], '5m')
        self.assertEqual(kwargs['client_body_buffer_size'], '16k')

    def test_cli_values_are_passed_to_docksible(self):
        result, fake_docksible, _ = self.run_cli([
            '--client-max-body-size', '64m',
            '--client-body-buffer-size', '32k',
        ])
        self.assertEqual(result, 0)
        kwargs = fake_docksible.call_args.kwargs
        self.assertEqual(kwargs['client_max_body_size'], '64m')
        self.assertEqual(kwargs['client_body_buffer_size'], '32k')

    def test_invalid_sizes_are_rejected_before_docksible_runs(self):
        cases = [
            (['--client-max-body-size', '5MB'], '--client-max-body-size'),
            (['--client-body-buffer-size', '16kb'], '--client-body-buffer-size'),
            (['--client-max-body-size', '5m;'], '--client-max-body-size'),
        ]
        for extra_argv, expected_arg in cases:
            with self.subTest(extra_argv=extra_argv):
                result, fake_docksible, output = self.run_cli(extra_argv)
                self.assertEqual(result, 1)
                fake_docksible.assert_not_called()
                self.assertIn('FATAL', output)
                self.assertIn(expected_arg, output)

    def test_help_documents_new_options(self):
        stdout = io.StringIO()
        with mock.patch.object(sys, 'argv', ['docksible', '--help']), \
                redirect_stdout(stdout):
            with self.assertRaises(SystemExit) as cm:
                cli.main()
        self.assertEqual(cm.exception.code, 0)
        help_text = stdout.getvalue()
        self.assertIn('--client-max-body-size', help_text)
        self.assertIn('--client-body-buffer-size', help_text)


class ValidateNginxArgsTestCase(unittest.TestCase):

    def validate(self, max_body='5m', buffer='16k'):
        args = Namespace(
            client_max_body_size=max_body,
            client_body_buffer_size=buffer,
        )
        validator = ArgValidator(args)
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            result = validator.validate_nginx_args()
        return result, stdout.getvalue()

    def test_accepts_nginx_sizes(self):
        for value in ['5m', '16k', '512K', '5M', '1g', '2G', '0', '1024']:
            with self.subTest(value=value):
                result, output = self.validate(max_body=value, buffer=value)
                self.assertEqual(result, 0, output)

    def test_rejects_malformed_sizes(self):
        for value in [
            '', '5MB', '16kb', 'm', '-1', '1.5m', '5 m', '5m;', '5m\n',
            'abc', '10mm', ' 5m', '5m ',
        ]:
            with self.subTest(value=value):
                result, output = self.validate(max_body=value)
                self.assertEqual(result, 1)
                self.assertIn('--client-max-body-size', output)

                result, output = self.validate(buffer=value)
                self.assertEqual(result, 1)
                self.assertIn('--client-body-buffer-size', output)

    def test_missing_attributes_are_ignored(self):
        validator = ArgValidator(Namespace())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(validator.validate_nginx_args(), 0)


if __name__ == '__main__':
    unittest.main()
