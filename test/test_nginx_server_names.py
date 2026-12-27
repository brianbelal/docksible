import os
import tempfile
import unittest

import crossplane
from jinja2 import Template
from docksible.docksible import Docksible


class TestNginxServerNames(unittest.TestCase):

    def test_rendered_server_names_are_separate_arguments(self):
        for letsencrypt in (False, True):
            with self.subTest(letsencrypt=letsencrypt), tempfile.TemporaryDirectory() as tmp:
                docksible = Docksible(user='root', host='localhost',
                                     action='redmine', private_data_dir=tmp,
                                     letsencrypt=letsencrypt)
                docksible._build_ansible_files()
                filenames = ['nginx.conf.j2']
                if letsencrypt:
                    filenames.append('nginx-ssl.conf.j2')
                for name in filenames:
                    with open(os.path.join(tmp, 'templates', name)) as source:
                        content = Template(source.read()).render(
                            ansible_host='example.test', internal_http_port=3000)
                    rendered = os.path.join(tmp, name + '.conf')
                    with open(rendered, 'w') as target:
                        target.write('http {\n' + content + '\n}\n')
                    config = crossplane.parse(rendered)
                    self.assertEqual(config['status'], 'ok', config['errors'])
                    servers = [item for item in config['config'][0]['parsed'][0]['block']
                               if item['directive'] == 'server']
                    self.assertTrue(servers)
                    for server in servers:
                        names = [item['args'] for item in server['block']
                                 if item['directive'] == 'server_name']
                        self.assertEqual(names, [['example.test', 'www.example.test']])
