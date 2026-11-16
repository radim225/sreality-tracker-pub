"""Security boundaries: HTML parser, JSON round-trip, and actual workflow shell."""
import copy
import json
import os
import shutil
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

import scrape
from listing_url import listing_id


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.active = False

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.active = True
            self.blocks.append('')

    def handle_endtag(self, tag):
        if tag == 'script':
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.blocks[-1] += data


class Security(unittest.TestCase):
    WORKFLOW = Path('.github/workflows/scrape.yml')

    def _workflow_text(self):
        """Workflow files are held locally until the token has the workflow scope."""
        if not self.WORKFLOW.exists():
            self.skipTest('scrape.yml není v repu (čeká na workflow scope)')
        return self.WORKFLOW.read_text()

    @unittest.skipUnless(shutil.which('node'), 'Node.js není k dispozici')
    def test_fmt_day_rejects_markup_in_listed_since(self):
        source = Path('scrape.py').read_text()
        fn = source.split('function fmtDay(iso) {', 1)[1].split('function daysBetween', 1)[0]
        script = ('function fmtDay(iso) {' + fn + '\n'
                  'process.stdout.write(JSON.stringify(['
                  'fmtDay("2026-09-27T15:00:00Z"), fmtDay("<b>xx</b>")]))')
        result = subprocess.run([shutil.which('node'), '-e', script], capture_output=True,
                                text=True, check=True)
        self.assertEqual(json.loads(result.stdout), ['27. 9. 2026', '—'])

    def test_json_roundtrip(self):
        value = {'text': '</ScRiPt><script>marker()</script>\u2028\u2029 & česky'}
        encoded = scrape.script_json(value)
        self.assertNotIn('<', encoded)
        self.assertEqual(json.loads(encoded), value)

    def test_full_renderer_keeps_untrusted_text_inside_json(self):
        snapshot = json.loads(Path('latest_snapshot.json').read_text())
        malicious = '</script><script>globalThis.securityMarker=1</script>'
        snapshot['comparables'][0]['title'] = malicious + '__HISTORY_JSON__'
        history = [{'id': 999, 'type': 'new', 'item': {'title': malicious}}]
        if snapshot['tracked']:
            snapshot['tracked'][0]['title'] = malicious + '__DATA_JSON__'
        target = Mock()
        with patch.object(scrape, 'DASHBOARD_PATH', target):
            scrape.render_dashboard(copy.deepcopy(snapshot), {'new': [], 'removed': [], 'price_changes': []}, snapshot['stats'], history)
        parser = Scripts()
        parser.feed(target.write_text.call_args.args[0])
        self.assertEqual(len(parser.blocks), 2)  # Leaflet and the application script
        app = parser.blocks[-1]
        for name in ['DATA', 'TRACKED', 'HISTORY']:
            line = next(line for line in app.splitlines() if line.startswith('const '+name+' = '))
            records = json.loads(line.removeprefix('const '+name+' = ').removesuffix(';'))
            if name == 'DATA':
                self.assertEqual(records[0]['title'], malicious+'__HISTORY_JSON__')
            elif name == 'HISTORY':
                self.assertEqual(records[0]['item']['title'], malicious)

    def test_workflow_treats_input_as_literal_argument(self):
        workflow = self._workflow_text()
        for command, variable in [('add_tracked.py', 'ADD_URL'), ('remove_tracked.py', 'REMOVE_URL')]:
            line = next(line.strip()[5:] for line in workflow.splitlines() if line.strip().startswith('run: python '+command))
            self.assertNotIn('${{', line)
            # Read argv instead of modifying tracked.json, preserving actual shell quoting.
            receiver = "python3 -c 'import sys; print(repr(sys.argv[1]))'"
            line = line.replace('python '+command, receiver, 1)
            payload = '$(printf SHOULD_NOT_RUN >&2)";echo ALSO_NOT_RUN;#'
            result = subprocess.run(['/bin/bash', '-c', line], env={**os.environ, variable: payload}, capture_output=True, text=True, check=True)
            self.assertEqual(result.stderr, '')
            self.assertEqual(result.stdout.strip(), repr(payload))

    def test_listing_host_and_scheme(self):
        self.assertEqual(listing_id('https://www.sreality.cz/detail/prodej/byt/1%2Bkk/x/123'), 123)
        self.assertEqual(listing_id('123', allow_id=True), 123)
        bez = 'https://www.bezrealitky.cz/nemovitosti-byty-domy/1079934-nabidka-prodej-bytu-podebradska-praha'
        self.assertEqual(listing_id(bez), 'bez-1079934')
        idnes = 'https://reality.idnes.cz/detail/pronajem/byt/praha-8-v-mezihori/6addf060616bccdf450d9450/'
        self.assertEqual(listing_id(idnes), 'idnes-6addf060616bccdf450d9450')
        for url in ['javascript:alert(1)/123', 'https://evil.example/detail/a/123',
                    'https://www.sreality.cz@evil.example/detail/a/123',
                    'https://www.sreality.cz/detail/a/123?x=1',
                    'https://www.sreality.cz/detail/a/$(id)/123',
                    'http://www.bezrealitky.cz/nemovitosti-byty-domy/1079934-nabidka',
                    'https://evil.example/nemovitosti-byty-domy/1079934-nabidka',
                    'https://www.bezrealitky.cz/nemovitosti-byty-domy/1079934-nabidka;x',
                    'https://www.sreality.cz/detail/a/1;2/123',
                    'https://reality.idnes.cz/detail/pronajem/byt/x/$(id)/',
                    'https://news.idnes.cz/detail/prodej/byt/praha/6addf060616bccdf450d9450/']:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    listing_id(url)

    def test_workflow_add_and_remove_use_env_not_inputs_in_run(self):
        """add_url / remove_url reach the shell only as "$ADD_URL" / "$REMOVE_URL"."""
        workflow = self._workflow_text()
        self.assertNotIn('${{ inputs.add_url }}', workflow)
        self.assertNotIn('${{ inputs.remove_url }}', workflow)
        self.assertIn('python add_tracked.py "$ADD_URL"', workflow)
        self.assertIn('python remove_tracked.py "$REMOVE_URL"', workflow)
        self.assertRegex(workflow, r'ADD_URL:\s*\$\{\{\s*github\.event\.inputs\.add_url\s*\}\}')
        self.assertRegex(workflow, r'REMOVE_URL:\s*\$\{\{\s*github\.event\.inputs\.remove_url\s*\}\}')
        in_run = False
        run_indent = 0
        for line in workflow.splitlines():
            stripped = line.strip()
            if stripped.startswith('run:'):
                script = line.split('run:', 1)[1].strip()
                if script in {'|', '>', '|-', '>-', ''}:
                    in_run = True
                    run_indent = len(line) - len(line.lstrip())
                else:
                    in_run = False
                    self.assertNotIn('${{', script)
                    self.assertNotIn('inputs.add_url', script)
                    self.assertNotIn('inputs.remove_url', script)
                continue
            if in_run:
                indent = len(line) - len(line.lstrip()) if stripped else run_indent + 1
                if stripped and indent <= run_indent:
                    in_run = False
                else:
                    self.assertNotIn('${{', line)
                    self.assertNotIn('inputs.add_url', line)
                    self.assertNotIn('inputs.remove_url', line)

    def test_workflow_does_not_inject_own_secrets_into_scrape(self):
        workflow = self._workflow_text()
        for name in (
            'OWN_PRICE_CZK', 'OWN_EXTRA_PRICES_CZK', 'OWN_DEPOSITS_CZK', 'OWN_LTV_PCT',
            'SREALITY_TRACKED_UNIT_DISPOSITION', 'SREALITY_TRACKED_UNIT_SQM', 'SREALITY_TRACKED_UNIT_COMPLETION',
        ):
            self.assertNotIn(f'{name}:', workflow)
            self.assertNotIn(f'secrets.{name}', workflow)

    def test_snapshots_are_gitignored(self):
        ignored = Path('.gitignore').read_text()
        self.assertRegex(ignored, r'(?m)^snapshots/')

    def test_workflow_uploads_snapshots_as_artifact_not_commit(self):
        workflow = self._workflow_text()
        self.assertIn('actions/upload-artifact', workflow)
        self.assertIn('snapshots/', workflow)
        # git add must not take the snapshots/ directory (other files still commit)
        for line in workflow.splitlines():
            stripped = line.strip()
            if stripped.startswith('git add') and 'snapshots' in stripped.split():
                self.fail(f'snapshots still staged for commit: {stripped}')

    def test_public_dashboard_omits_own_card_even_when_secrets_are_set(self):
        snapshot = json.loads(Path('latest_snapshot.json').read_text())
        marker_price = 918273645
        marker_garage = 817263544
        marker_deposit = 726354433
        saved = (
            scrape.OWN_PROPERTY['price_czk'],
            dict(scrape.OWN_EXTRA_PRICES),
            scrape.OWN_DEPOSITS_CZK,
        )
        scrape.OWN_PROPERTY['price_czk'] = marker_price
        scrape.OWN_EXTRA_PRICES = {'garaz': marker_garage, 'komora': 90_000}
        scrape.OWN_DEPOSITS_CZK = marker_deposit
        try:
            target = Mock()
            with patch.object(scrape, 'DASHBOARD_PATH', target):
                scrape.render_dashboard(
                    copy.deepcopy(snapshot),
                    {'new': [], 'removed': [], 'price_changes': []},
                    snapshot['stats'],
                    [],
                )
            html = target.write_text.call_args.args[0]
            self.assertNotIn('ownCard', html)
            self.assertNotIn(str(marker_price), html)
            self.assertNotIn(str(marker_garage), html)
            self.assertNotIn(str(marker_deposit), html)
            self.assertIn('id="manageCard"', html)
            self.assertIn('id="dealsCard"', html)
        finally:
            scrape.OWN_PROPERTY['price_czk'], scrape.OWN_EXTRA_PRICES, scrape.OWN_DEPOSITS_CZK = saved

    def test_own_finance_tripwire(self):
        with self.assertRaises(RuntimeError):
            scrape.reject_own_finance_in_public_html('<div class="card" id="ownCard"></div>')
        scrape.reject_own_finance_in_public_html('<div class="card" id="estimateCard"></div>')

    def test_committed_pages_html_has_no_own_card(self):
        for name in ('dashboard.html', 'index.html'):
            text = Path(name).read_text(encoding='utf-8')
            self.assertNotIn('id="ownCard"', text, name)
            self.assertNotIn("id='ownCard'", text, name)

    def test_locality_ui_requires_explicit_local_render(self):
        """Street alone is not enough; SREALITY_LOCAL_RENDER must be exactly 1."""
        import sources
        snapshot = json.loads(Path('latest_snapshot.json').read_text())
        changes = {'new': [], 'removed': [], 'price_changes': []}
        fictional_street = 'Testovaci'

        def rendered(**env):
            target = Mock()
            updates = {
                'SREALITY_TRACKED_UNIT_STREET': env.get('street', ''),
                'SREALITY_LOCAL_RENDER': env.get('local_render', ''),
            }
            with patch.dict(os.environ, updates, clear=False):
                if not updates['SREALITY_TRACKED_UNIT_STREET']:
                    os.environ.pop('SREALITY_TRACKED_UNIT_STREET', None)
                if not updates['SREALITY_LOCAL_RENDER']:
                    os.environ.pop('SREALITY_LOCAL_RENDER', None)
                self.assertEqual(sources.locality_ui_enabled(),
                                 env.get('local_render') == '1' and bool(env.get('street')))
                with patch.object(scrape, 'DASHBOARD_PATH', target):
                    scrape.render_dashboard(
                        copy.deepcopy(snapshot), changes, snapshot['stats'], [])
            return target.write_text.call_args.args[0]

        for html in (
            rendered(),
            rendered(street=fictional_street),
            rendered(local_render='1'),
            rendered(street=fictional_street, local_render='true'),
            rendered(street=fictional_street, local_render='0'),
        ):
            self.assertNotIn('in_tracked_locality', html)
            self.assertNotIn('trackedLocalityCard', html)
            self.assertNotIn('filterTrackedLocality', html)

        html = rendered(street=fictional_street, local_render='1')
        self.assertIn('trackedLocalityCard', html)
        self.assertIn('filterTrackedLocality', html)
        self.assertIn('Lokalita sledovaného bytu', html)

    def _scrape_workflow_path(self):
        """Repo workflow first; held copy only via HELD_WORKFLOWS_DIR."""
        repo_wf = Path(__file__).resolve().parent / '.github' / 'workflows' / 'scrape.yml'
        if repo_wf.is_file():
            return repo_wf
        held_dir = (os.environ.get('HELD_WORKFLOWS_DIR') or '').strip()
        if not held_dir:
            self.skipTest('scrape.yml není v repu a HELD_WORKFLOWS_DIR není nastavené')
        root = Path(held_dir)
        candidates = [
            root / 'sreality' / 'workflows' / 'scrape.yml',
            root / 'workflows' / 'scrape.yml',
            root / 'scrape.yml',
        ]
        if root.is_file() and root.name == 'scrape.yml':
            candidates.append(root)
        for path in candidates:
            if path.is_file():
                return path
        self.skipTest('scrape.yml není v repu ani v HELD_WORKFLOWS_DIR')

    def test_tracked_locality_flag_requires_local_render(self):
        """parse_comparable / extra sources must not set the flag on street alone."""
        import sources
        street = 'Testovaci'
        rec = {
            'id': 1,
            'name': 'Byt 2+kk 50 m',
            'locality': {'street': street, 'cityPart': 'Testov'},
            'priceCzk': 100000,
        }
        with patch.dict(os.environ, {'SREALITY_TRACKED_UNIT_STREET': street}, clear=False):
            os.environ.pop('SREALITY_LOCAL_RENDER', None)
            self.assertFalse(sources.locality_ui_enabled())
            self.assertTrue(sources.in_tracked_locality(street))
            self.assertFalse(sources.tracked_locality_flag(street))
            self.assertFalse(scrape.parse_comparable(rec, 'prodej')['in_tracked_locality'])
        with patch.dict(os.environ, {
            'SREALITY_TRACKED_UNIT_STREET': street,
            'SREALITY_LOCAL_RENDER': '1',
        }, clear=False):
            self.assertTrue(sources.tracked_locality_flag(street))
            self.assertTrue(scrape.parse_comparable(rec, 'prodej')['in_tracked_locality'])
            self.assertFalse(sources.tracked_locality_flag('Jina ulice'))

    def test_workflow_guards_tracked_locality_in_public_pages(self):
        text = self._scrape_workflow_path().read_text()
        self.assertIn('in_tracked_locality', text)
        self.assertIn('trackedLocalityCard', text)
        self.assertIn('filterTrackedLocality', text)
        for name in ('index.html', 'dashboard.html', 'gone_archive.json'):
            self.assertRegex(
                text,
                rf'(?s)for f in index\.html dashboard\.html gone_archive\.json;.*'
                rf'\[ ! -f "\$f" \].*exit 1',
            )
            self.assertIn(name, text)
        self.assertRegex(
            text,
            r'grep -E -q "in_tracked_locality\|trackedLocalityCard\|filterTrackedLocality"'
            r' index\.html dashboard\.html gone_archive\.json',
        )
        # Missing file and a leak must both fail the build.
        pre, _, rest = text.partition(
            'for f in index.html dashboard.html gone_archive.json;'
        )
        self.assertTrue(rest, 'test -f loop over public Pages files is missing')
        self.assertIn('exit 1', rest.split('grep -E -q', 1)[0])
        self.assertIn('exit 1', rest.split('grep -E -q', 1)[1][:400])


    # --- workflow hardening (Security 16. 11.) ----------------------------- #
    WORKFLOW_NAMES = ('developers.yml', 'scrape.yml', 'tests.yml')
    WRITE_JOBS = {'developers.yml': 'snapshot', 'scrape.yml': 'scrape'}

    def _workflow_dir(self):
        """Repo .github/workflows first; held copy only via HELD_WORKFLOWS_DIR."""
        repo_dir = Path(__file__).resolve().parent / '.github' / 'workflows'
        if (repo_dir / 'scrape.yml').is_file():
            return repo_dir
        held_dir = (os.environ.get('HELD_WORKFLOWS_DIR') or '').strip()
        if not held_dir:
            self.skipTest('workflowy nejsou v repu a HELD_WORKFLOWS_DIR není nastavené')
        root = Path(held_dir)
        for path in (root / 'sreality' / 'workflows', root / 'workflows', root):
            if (path / 'scrape.yml').is_file():
                return path
        self.skipTest('workflowy nejsou v repu ani v HELD_WORKFLOWS_DIR')

    def _workflows(self):
        root = self._workflow_dir()
        found = {name: (root / name).read_text() for name in self.WORKFLOW_NAMES
                 if (root / name).is_file()}
        self.assertEqual(set(found), set(self.WORKFLOW_NAMES))
        return found

    @staticmethod
    def _steps(text):
        """[(name, block_text)] for every step of the (single-job) workflow."""
        steps, current = [], None
        for line in text.splitlines():
            if line.startswith('      - name: '):
                current = [line.split('- name: ', 1)[1].strip(), [line]]
                steps.append(current)
            elif current is not None and (line.startswith('       ') or not line.strip()):
                current[1].append(line)
            else:
                current = None
        return [(name, '\n'.join(body)) for name, body in steps]

    def test_workflows_top_level_permissions_are_read_only(self):
        import re
        for name, text in self._workflows().items():
            with self.subTest(workflow=name):
                self.assertRegex(text, r'(?m)^permissions:\n  contents: read\s*$')
                self.assertNotRegex(text, r'(?m)^  contents: write')
                writes = re.findall(r'(?m)^  ([a-z_-]+):\n(?:    .*\n)*?    permissions:\n      contents: write', text)
                expected = [self.WRITE_JOBS[name]] if name in self.WRITE_JOBS else []
                self.assertEqual(writes, expected)
                self.assertEqual(text.count('contents: write'), len(expected))

    def test_workflows_never_expand_expressions_inside_run(self):
        for name, text in self._workflows().items():
            in_run, run_indent = False, 0
            for lineno, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith('run:'):
                    script = line.split('run:', 1)[1].strip()
                    if script in {'|', '>', '|-', '>-', ''}:
                        in_run, run_indent = True, len(line) - len(line.lstrip())
                    else:
                        in_run = False
                        self.assertNotIn('${{', script, f'{name}:{lineno}')
                    continue
                if in_run:
                    indent = len(line) - len(line.lstrip()) if stripped else run_indent + 1
                    if stripped and indent <= run_indent:
                        in_run = False
                    else:
                        self.assertNotIn('${{', line, f'{name}:{lineno}')

    def test_developers_dry_run_goes_through_env(self):
        text = self._workflows()['developers.yml']
        self.assertNotIn('github.event.inputs.dry_run', text)
        self.assertRegex(text, r'DRY_RUN: \$\{\{ inputs\.dry_run \}\}')
        self.assertIn('if [ "$DRY_RUN" = "true" ]; then', text)

    def test_actions_are_pinned_to_full_commit_sha(self):
        import re
        for name, text in self._workflows().items():
            for line in text.splitlines():
                if 'uses:' not in line:
                    continue
                with self.subTest(workflow=name, line=line.strip()):
                    self.assertRegex(line.strip(), r'^(- )?uses: [\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d+$')

    def test_mortgage_payment_only_in_post_push_notification_step(self):
        text = self._workflows()['scrape.yml']
        steps = self._steps(text)
        names = [name for name, _ in steps]
        with_mortgage = [name for name, body in steps if 'MORTGAGE_PAYMENT_CZK' in body]
        self.assertEqual(with_mortgage, ['Send notification'])
        self.assertGreater(names.index('Send notification'), names.index('Commit and push results'))
        body = dict(steps)
        scraper = body['Run scraper']
        self.assertNotIn('MORTGAGE', scraper)
        self.assertIn('SREALITY_DEFER_NOTIFY: "1"', scraper)
        self.assertIn('python notify.py send-staged', body['Send notification'])
        # The leak guard greps for the name; what must not appear is the value.
        for name in names[names.index('Run scraper'):names.index('Commit and push results') + 1]:
            self.assertNotIn('secrets.MORTGAGE', body[name], name)
            self.assertNotRegex(body[name], r'MORTGAGE_[A-Z_]*:', name)
        self.assertEqual(text.count('secrets.MORTGAGE'), 1)

    def test_no_personal_env_in_any_workflow(self):
        for name, text in self._workflows().items():
            with self.subTest(workflow=name):
                for line in text.splitlines():
                    if line.strip().startswith('#') or 'grep' in line:
                        continue
                    for prefix in ('OWN_', 'SREALITY_TRACKED_UNIT_', 'SREALITY_LOCAL_RENDER'):
                        self.assertNotRegex(line, rf'\b{prefix}[A-Z_]*:', line)
                        self.assertNotIn(f'secrets.{prefix}', line)

    def test_invalid_mortgage_payment_is_not_echoed(self):
        import notify
        bogus = 'nan-marker'
        with patch.dict(os.environ, {'MORTGAGE_PAYMENT_CZK': bogus}, clear=False):
            with self.assertRaises(notify.NotifyError) as ctx:
                notify.mortgage_payment()
        self.assertEqual(str(ctx.exception), 'MORTGAGE_PAYMENT_CZK is not a number')
        self.assertNotIn(bogus, str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)

    def test_deferred_notification_round_trip(self):
        import tempfile
        import notify
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'notify-meta.json'
            env = {'SREALITY_NOTIFY_META_PATH': str(path), 'SREALITY_DEFER_NOTIFY': '1'}
            with patch.dict(os.environ, env, clear=False):
                self.assertTrue(notify.deferred())
                self.assertEqual(notify.staged_meta_path(), path)
                # Missing file: nothing due, not an error.
                self.assertEqual(notify.send_staged(), [])
                meta = {'week': '2026-W46'}
                notify.stage([{'kind': 'weekly', 'meta': meta}])
                self.assertTrue(path.is_file())
                with patch.object(notify, 'notify', Mock(return_value='telegram')) as sent:
                    self.assertEqual(notify.send_staged(), ['telegram'])
                sent.assert_called_once_with(meta, dry_run=False, kind='weekly')
                # Nothing due this run: a stale file from earlier must not resend.
                notify.stage([])
                self.assertFalse(path.exists())
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('SREALITY_DEFER_NOTIFY', None)
                self.assertFalse(notify.deferred())

    def test_deferred_send_reports_every_failure(self):
        import tempfile
        import notify
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'meta.json'
            notify.stage([{'kind': 'weekly', 'meta': {}}, {'kind': 'monthly', 'meta': {}}], path)
            calls = []

            def fake(meta, dry_run=False, kind='weekly'):
                calls.append(kind)
                if kind == 'weekly':
                    raise notify.NotifyError('down')
                return 'ntfy'

            with patch.object(notify, 'notify', fake):
                with self.assertRaises(notify.NotifyError):
                    notify.send_staged(path)
            self.assertEqual(calls, ['weekly', 'monthly'])

if __name__ == '__main__':
    unittest.main()
