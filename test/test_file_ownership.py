from getpass import getuser
import os
import subprocess
import sys
import tempfile
import unittest
import yaml
from ansible_runner import interface as runner_interface
from docksible.docksible import Docksible


def _venv_env():
    env = os.environ.copy()
    bin_dir = os.path.dirname(sys.executable)
    env['PATH'] = f"{bin_dir}:{env.get('PATH', '')}"
    return env


class TestFileOwnership(unittest.TestCase):

    def _build_docksible(self, private_data_dir, action='wordpress',
                         letsencrypt=False, ssh_proxy=False, phpmyadmin=False):
        docksible = Docksible(
            user=getuser(),
            host='localhost',
            action=action,
            private_data_dir=private_data_dir,
            database_root_password='rootpassword',
            database_username='db-username',
            database_password='password',
            database_name='wordpress',
            letsencrypt=letsencrypt,
            domain='example.com' if letsencrypt else None,
            email='me@me.me' if letsencrypt else None,
            test_cert=letsencrypt,
            ssh_proxy=ssh_proxy,
            phpmyadmin=phpmyadmin,
            site_title='My Site',
            admin_username='admin',
            admin_password='passwordpassword',
            admin_email='me@me.me',
            app_name='myapp' if action == 'custom-app' else None,
            app_image='example/app:latest' if action == 'custom-app' else None,
        )
        docksible._update_extravars()
        docksible._build_ansible_files()
        return docksible

    def test_playbook_gathers_facts_without_become_and_sets_dir_ownership(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            docksible = self._build_docksible(
                tmpdir, action='wordpress', letsencrypt=True
            )
            playbook_path = os.path.join(
                tmpdir, docksible.playbook_builder.playbook_filename
            )
            with open(playbook_path, 'r', encoding='utf-8') as fh:
                playbook = yaml.safe_load(fh)

        play = playbook[0]
        self.assertTrue(play['become'])
        self.assertFalse(play['gather_facts'])

        tasks = play['tasks']
        self.assertIn('setup', tasks[0])
        self.assertFalse(tasks[0]['become'])

        tasks_by_name = {task['name']: task for task in tasks}
        for dir_task_name in [
            'Create Docker Compose directory',
            'Create Docker volumes directory',
            'Create the directory tree for Docker volumes',
        ]:
            self.assertIn(dir_task_name, tasks_by_name)
            file_args = tasks_by_name[dir_task_name]['file']
            self.assertEqual(file_args['owner'], '{{ ansible_user }}')
            self.assertEqual(
                file_args['group'],
                '{{ ansible_user_gid | default(ansible_user) }}',
            )

        for tpl_task_name in [
            'Copy the Nginx Configuration',
            'Load Docker-Compose file',
            'Load SSL enabled nginx.conf',
        ]:
            self.assertIn(tpl_task_name, tasks_by_name)
            tpl_args = tasks_by_name[tpl_task_name]['template']
            self.assertEqual(tpl_args['owner'], '{{ ansible_user }}')
            self.assertEqual(
                tpl_args['group'],
                '{{ ansible_user_gid | default(ansible_user) }}',
            )

    def test_generated_playbooks_pass_ansible_syntax_check(self):
        ansible_playbook = os.path.join(
            os.path.dirname(sys.executable), 'ansible-playbook'
        )
        ansible_galaxy = os.path.join(
            os.path.dirname(sys.executable), 'ansible-galaxy'
        )
        has_community_docker = (
            subprocess.run(
                [ansible_galaxy, 'collection', 'list', 'community.docker'],
                capture_output=True,
                text=True,
                env=_venv_env(),
            ).returncode
            == 0
        )

        cases = [
            ('setup-docker-compose', False, False, False),
            ('nginx', False, False, False),
            ('wordpress', True, True, True),
            ('joomla', False, False, False),
            ('redmine', True, False, True),
            ('custom-app', False, True, False),
        ]
        for action, letsencrypt, ssh_proxy, phpmyadmin in cases:
            with self.subTest(action=action, letsencrypt=letsencrypt):
                with tempfile.TemporaryDirectory() as tmpdir:
                    docksible = self._build_docksible(
                        tmpdir,
                        action=action,
                        letsencrypt=letsencrypt,
                        ssh_proxy=ssh_proxy,
                        phpmyadmin=phpmyadmin,
                    )
                    playbook_path = os.path.join(
                        tmpdir, docksible.playbook_builder.playbook_filename
                    )
                    with open(playbook_path, 'r', encoding='utf-8') as fh:
                        parsed = yaml.safe_load(fh)
                    self.assertIsInstance(parsed, list)
                    self.assertGreater(len(parsed[0]['tasks']), 0)

                    if action == 'setup-docker-compose' or has_community_docker:
                        res = subprocess.run(
                            [ansible_playbook, '--syntax-check', playbook_path],
                            capture_output=True,
                            text=True,
                            env=_venv_env(),
                        )
                        self.assertEqual(
                            res.returncode, 0, msg=res.stdout + res.stderr
                        )

    def test_user_home_and_ownership_via_ansible_runner(self):
        user = getuser()
        expected_uid = os.getuid()
        expected_gid = os.getgid()

        with tempfile.TemporaryDirectory() as tmpdir:
            priv_dir = os.path.join(tmpdir, 'private_data')
            fake_home = os.path.join(tmpdir, 'home', user)
            os.makedirs(priv_dir)
            os.makedirs(fake_home)

            docksible = self._build_docksible(
                priv_dir, action='wordpress', letsencrypt=True, ssh_proxy=True
            )
            playbook_path = os.path.join(
                priv_dir, docksible.playbook_builder.playbook_filename
            )
            with open(playbook_path, 'r', encoding='utf-8') as fh:
                playbook = yaml.safe_load(fh)

            # Execute fact gathering and all file/template tasks from the generated
            # playbook (excluding apt/user/docker tasks that require Ubuntu root).
            user_dir_task_names = {
                'Gather facts as Ansible user',
                'Create Docker Compose directory',
                'Create Docker volumes directory',
                'Create the directory tree for Docker volumes',
                'Copy the Nginx Configuration',
                'Load Docker-Compose file',
                'Load SSL enabled nginx.conf',
            }
            subset_play = dict(playbook[0])
            subset_play['tasks'] = [
                t for t in playbook[0]['tasks'] if t['name'] in user_dir_task_names
            ]
            subset_playbook_name = 'ownership_subset.yml'
            with open(
                os.path.join(priv_dir, subset_playbook_name), 'w', encoding='utf-8'
            ) as fh:
                yaml.dump([subset_play], fh)

            extravars = dict(docksible.extravars)
            # Local test runs without sudo; override play-level become for file
            # tasks while preserving setup's explicit become: false.
            extravars['ansible_become'] = False

            env = _venv_env()
            old_home = os.environ.get('HOME')
            old_path = os.environ.get('PATH')
            os.environ['HOME'] = fake_home
            os.environ['PATH'] = env['PATH']
            try:
                runner = runner_interface.run(
                    private_data_dir=priv_dir,
                    playbook=subset_playbook_name,
                    inventory=docksible.inventory,
                    extravars=extravars,
                    quiet=True,
                )
            finally:
                if old_home is not None:
                    os.environ['HOME'] = old_home
                if old_path is not None:
                    os.environ['PATH'] = old_path

            self.assertEqual(runner.rc, 0)

            expected_paths = [
                os.path.join(fake_home, 'docker-compose'),
                os.path.join(fake_home, 'docker-compose', 'docker-compose.yml'),
                os.path.join(fake_home, 'docker-compose-volumes'),
                os.path.join(fake_home, 'docker-compose-volumes', 'db-data'),
                os.path.join(fake_home, 'docker-compose-volumes', 'nginx-data'),
                os.path.join(
                    fake_home, 'docker-compose-volumes', 'nginx-data', 'nginx.conf'
                ),
                os.path.join(fake_home, 'docker-compose-volumes', 'app-data'),
                os.path.join(fake_home, 'docker-compose-volumes', 'ssh-proxy-data'),
                os.path.join(fake_home, 'docker-compose-volumes', 'certbot-data'),
            ]
            for path in expected_paths:
                self.assertTrue(os.path.exists(path), msg=f'Missing {path}')
                st = os.stat(path)
                self.assertEqual(st.st_uid, expected_uid)
                self.assertEqual(st.st_gid, expected_gid)

            compose_file = os.path.join(
                fake_home, 'docker-compose', 'docker-compose.yml'
            )
            with open(compose_file, 'r', encoding='utf-8') as fh:
                compose_content = fh.read()
            self.assertIn(
                f'{fake_home}/docker-compose-volumes/nginx-data:/etc/nginx/conf.d',
                compose_content,
            )
            self.assertIn(
                f'{fake_home}/docker-compose-volumes/app-data:/var/www/html',
                compose_content,
            )

            # Re-run directory and base config tasks to verify idempotency.
            idempotent_task_names = user_dir_task_names - {
                'Load SSL enabled nginx.conf'
            }
            idempotent_play = dict(playbook[0])
            idempotent_play['tasks'] = [
                t for t in playbook[0]['tasks'] if t['name'] in idempotent_task_names
            ]
            idempotent_playbook_name = 'ownership_idempotent.yml'
            with open(
                os.path.join(priv_dir, idempotent_playbook_name),
                'w',
                encoding='utf-8',
            ) as fh:
                yaml.dump([idempotent_play], fh)

            os.environ['HOME'] = fake_home
            os.environ['PATH'] = env['PATH']
            try:
                runner_init = runner_interface.run(
                    private_data_dir=priv_dir,
                    playbook=idempotent_playbook_name,
                    inventory=docksible.inventory,
                    extravars=extravars,
                    quiet=True,
                )
                self.assertEqual(runner_init.rc, 0)
                runner_rerun = runner_interface.run(
                    private_data_dir=priv_dir,
                    playbook=idempotent_playbook_name,
                    inventory=docksible.inventory,
                    extravars=extravars,
                    quiet=True,
                )
                self.assertEqual(runner_rerun.rc, 0)
                self.assertEqual(runner_rerun.stats.get('changed', {}), {})
            finally:
                if old_home is not None:
                    os.environ['HOME'] = old_home
                if old_path is not None:
                    os.environ['PATH'] = old_path
