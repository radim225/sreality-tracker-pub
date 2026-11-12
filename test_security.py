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


if __name__ == '__main__':
    unittest.main()
