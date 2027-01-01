#!/usr/bin/env python3
"""Serve synthetic owner scenarios with real admission and loopback-only transport.

The driver supplies local paths and a scenario; every response retains production
normalisation and pricing admission. Serving failures still close the server.
"""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
import types
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
from webapp import server as webapp


from tests.internal_password_browser_harness import (
    HarnessClock, HarnessHandler, configure_auth_env, configure_database_storage, configure_sqlite_storage, parse_storage,
)


def main() -> int:
    # --storage sqlite keeps quotes with their owners in a database; --storage database is live's own modes on the
    # disposable PostgreSQL service (tests/disposable_database_mode.py); the default is files.
    storage, sys.argv[1:] = parse_storage(sys.argv[1:])
    # --canonical-catalogue <file> rewrites a synthetic catalogue as the app keeps one, before anything is served from it.
    if '--canonical-catalogue' in sys.argv:
        index = sys.argv.index('--canonical-catalogue')
        catalogue = Path(sys.argv[index + 1])
        del sys.argv[index:index + 2]
        catalogue.write_text(json.dumps(webapp.pricing_reference_catalog_payload(
            json.loads(catalogue.read_text(encoding='utf-8'))), indent=2), encoding='utf-8')
    postgres = None
    if storage == 'database':
        from tests.disposable_database_mode import bootstrap_settings
        postgres = bootstrap_settings()  # read before configure_auth_env clears every SQAG_* name
    configure_auth_env()
    os.environ.update({
        'SQAG_DISABLE_DOTENV':'1','QUOTE_DATA_ROOT':sys.argv[2],'QUOTE_OUTPUT_ROOT':sys.argv[3],
        'QUOTE_TMP_ROOT':sys.argv[4],'QUOTE_LOG_ROOT':sys.argv[5],
        'SQAG_LOCAL_PRICING_REFERENCES_ROOT':sys.argv[6],'OPENROUTER_API_KEY':'','DEEPSEEK_API_KEY':''})
    if storage == 'sqlite':
        configure_sqlite_storage()
    if storage == 'database':
        # A stop signal unwinds through the finally block, so the database and the roles it created are dropped.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        database = configure_database_storage(postgres)
        try:
            return serve(storage)
        finally:
            database.drop()
    return serve(storage)


def serve(storage: str) -> int:
    _alpha_default=webapp.default_runtime_workspace
    def _alpha_workspace():
        value=_alpha_default()
        for key in ('company','workspace'):
            target=value.get(key)
            if isinstance(target,dict): target.update({'id':'workspace-internal-alpha','slug':'workspace-internal-alpha','display_name':'Synthetic Internal Alpha'})
        return value
    webapp.default_runtime_workspace=_alpha_workspace
    webapp.profiles_root=lambda:Path(sys.argv[7]).resolve()
    webapp.is_allowed_host_header=lambda _host:True
    import socket as _alpha_socket
    _alpha_real_connect=_alpha_socket.socket.connect
    _alpha_real_getaddrinfo=_alpha_socket.getaddrinfo
    def _alpha_loopback_lookup(host,*args,**kwargs):
        if str(host).lower() not in ('127.0.0.1','::1','localhost'): raise RuntimeError('external DNS lookup blocked by owner UAT local harness')
        return _alpha_real_getaddrinfo(host,*args,**kwargs)
    _alpha_socket.getaddrinfo=_alpha_loopback_lookup
    def _alpha_loopback_only(sock,address):
        host=address[0] if isinstance(address,tuple) else str(address)
        if host not in ('127.0.0.1','::1','localhost'): raise RuntimeError('external socket connection blocked by owner UAT local harness')
        return _alpha_real_connect(sock,address)
    _alpha_socket.socket.connect=_alpha_loopback_only
    # The owner driver supplies a synthetic scenario; production normalisation
    # and pricing admission still process every response. No provider is called.
    scenario_path = Path(sys.argv[8]).resolve()
    mock_invocations = 0
    def owner_mock_provider(payload, api_key, auth_session=None, *, draft_configuration):
        nonlocal mock_invocations
        if api_key != 'ordinary-mock-only-no-network': raise RuntimeError('unexpected provider marker')
        if not isinstance(draft_configuration, webapp.OpenAIDraftConfiguration): raise RuntimeError('missing captured draft configuration')
        if draft_configuration.analysis_mode != webapp.draft_analysis_mode(payload): raise RuntimeError('draft mode mismatch')
        if not (webapp.valid_openai_model_identifier(draft_configuration.model) and webapp.valid_openai_reasoning_effort(draft_configuration.reasoning_effort)): raise RuntimeError('malformed synthetic draft configuration')
        authority = webapp.exact_pricing_reference_authority(payload, auth_session=auth_session)
        if not authority.get('ok'): raise RuntimeError('fixture pricing authority did not resolve')
        scenario = json.loads(scenario_path.read_text(encoding='utf-8'))
        raw = scenario['raw']
        # The provider path turns the AI's quantity_estimated flags into Est. marks before admission.
        if scenario.get('mark_estimates'): webapp.mark_ai_estimated_quantities(raw)
        # The sizing step of a real draft, which asks staff about a line whose size the reply leaves open.
        if scenario.get('complete_quantities'): raw = webapp.complete_predicted_quantities(raw, payload, auth_session)
        mock_invocations += 1
        (Path(sys.argv[2]).parent/'mock-provider-count.json').write_text(json.dumps({'mock_invocations':mock_invocations,'ai':'switched off'})+'\n')
        draft = webapp.normalize_ai_draft(raw,payload,require_confidence=True,auth_session=auth_session)
        return webapp.model_intake.with_basis_checks(draft,raw,payload,line_id=webapp.basis_line_id_of)
    original_reader = webapp.read_dotenv_value
    webapp.read_dotenv_value = lambda name: 'ordinary-mock-only-no-network' if name == webapp.OPENROUTER_API_KEY_ENV_NAME else original_reader(name)
    webapp.request_openai_quote_basis = owner_mock_provider
    # A scenario with a booth of its own ({parts, size, seconds}) has a 3D helper, which answers every 3D file with it. While these files
    # are beside the scenario it keeps the file it has (and says so in it), or is not there.
    hold_reading, helper_gone = scenario_path.parent / 'hold-3d-reading', scenario_path.parent / '3d-helper-gone'
    if scenario_path.is_file() and json.loads(scenario_path.read_text(encoding='utf-8')).get('design'):
        from tests import stand_in_design_helper
        def owner_mock_helper(kind):
            if helper_gone.exists(): raise ConnectionRefusedError('made up: the 3D helper is not there')
            if hold_reading.exists():
                with hold_reading.open('a', encoding='utf-8') as waiting: waiting.write('waiting\n')
                limit = time.monotonic() + 120
                while hold_reading.exists():
                    if time.monotonic() > limit: raise RuntimeError('the held 3D reading was never let go')
                    time.sleep(0.05)
            design = json.loads(scenario_path.read_text(encoding='utf-8'))['design']
            time.sleep(design.get('seconds', 0))
            return stand_in_design_helper.converted(kind, stand_in_design_helper.booth(design['parts']), design['size'])
        stand_in_design_helper.use(webapp, owner_mock_helper)
    # A scenario may also answer the pricing import; the reply still passes the import contract.
    pricing_import = json.loads(scenario_path.read_text(encoding='utf-8')).get('pricing_import') if scenario_path.is_file() else None
    if pricing_import is not None:
        original_gateway = webapp.configured_ai_gateway
        webapp.configured_ai_gateway = lambda *args, **kwargs: (
            None if args[:1] == ('pricing_reference_import',) else original_gateway(*args, **kwargs))
        webapp.request_openai_pricing_catalog_import = lambda *_args, **_kwargs: webapp.PRICING_IMPORT.admit(pricing_import)
    if storage != 'file':
        # Saving the seed reference would ask the AI for matching terms; the fixture rows already have them.
        webapp.ai_pricing_reference_metadata_enrichment = lambda _filename, items, **_kwargs: (items, [])
    # And the Re chat: the reply keeps the selected line's words and gives it this tag.
    basis_chat_tag = json.loads(scenario_path.read_text(encoding='utf-8')).get('basis_chat_tag') if scenario_path.is_file() else None
    if basis_chat_tag:
        def owner_mock_basis_chat(payload, auth_session=None):
            chat = payload['basis_chat']
            line = next(section for section in payload['quote_basis_sections'] if section['id'] == chat['field'])['lines'][chat['line_index']]
            return webapp.normalize_basis_chat_result({'intent': 'proposal', 'answer': None, 'question': None, 'proposal': {
                'message': 'Change this line?',
                'replacement_line': {'tag': basis_chat_tag, 'text': line['text'], 'quantity': None, 'unit': None},
            }}, payload, 'openrouter')
        webapp.request_configured_basis_chat = owner_mock_basis_chat
    # Or the driver writes each reply's replacement_line (text, tag, quantity, unit) to basis-chat-reply.json
    # beside the scenario before it sends; the server still admits it as a revise_line_v1 provider reply.
    if scenario_path.is_file() and json.loads(scenario_path.read_text(encoding='utf-8')).get('basis_chat_reply'):
        def owner_mock_basis_chat_reply(payload, auth_session=None):
            reply = json.loads((scenario_path.parent / 'basis-chat-reply.json').read_text(encoding='utf-8'))
            # #430 R3: the earlier turns the server admitted for this message, for the driver to check.
            (scenario_path.parent / 'basis-chat-seen.json').write_text(
                json.dumps(webapp.revise_conversation_turns(payload)), encoding='utf-8')
            # And the words the AI is asked, as the app's own prompt has them.
            (scenario_path.parent / 'basis-chat-asked.txt').write_text(webapp.build_basis_chat_prompt(payload), encoding='utf-8')
            if 'question' in reply:
                return webapp.normalize_basis_chat_result(
                    {'intent': 'clarification', 'answer': None, 'question': reply['question'], 'proposal': None}, payload, 'openrouter')
            return webapp.normalize_basis_chat_result({'intent': 'proposal', 'answer': None, 'question': None, 'proposal': {
                'message': 'Change this line?', 'replacement_line': reply,
            }}, payload, 'openrouter')
        webapp.request_configured_basis_chat = owner_mock_basis_chat_reply
    original_cookie_header = webapp.cookie_header_value
    webapp.cookie_header_value = lambda *args, **kwargs: original_cookie_header(
        *args, **kwargs
    ).replace("; Secure", "")

    # While this file is beside the scenario, quotes are saved as before the PDF page limit: for quotes that hold more.
    page_limit, before_page_limit = webapp.MAX_DRAFT_PDF_PAGES, scenario_path.parent / 'before-pdf-page-limit'
    # And while one of these is, quotes are saved as before a later rule: amounts worked out as binary numbers, or a line at an
    # exchange rate converted whole (scripts/commercial_amounts.py), or a line's words without a colon before a number (#334).
    def binary(value, multiplier, _saved=None):
        return webapp.round_commercial_cents(value * multiplier)
    def without_colons(value, _clean=webapp.clean_customer_quote_line_text):
        return _clean(re.sub(r':\s*(?=[0-9])', ' ', _clean(value)))
    rules = {name: getattr(webapp, name) for name in ('row_basis_amount', 'converted_line_amount', 'tax_cents', 'clean_customer_quote_line_text')}
    earlier_rules = {
        'before-exact-cents': {'row_basis_amount': binary, 'tax_cents': binary,
                               'converted_line_amount': lambda *, rate, basis_amount, **_numbers: binary(basis_amount, rate)},
        'before-converted-lines': {'converted_line_amount': lambda *, rate, basis_amount, saved=None, **_numbers:
                                   webapp.round_commercial_cents(basis_amount, rate, saved)},
        'before-kept-colons': {'clean_customer_quote_line_text': without_colons},
    }
    # While this file is beside the scenario, every Excel run waits once its file is made, and says so by a line in it, so
    # a driver can have two runs on one quote overlap. A driver that never takes it away fails its runs after a minute.
    hold_excel, make_file = scenario_path.parent / 'hold-excel', webapp.subprocess.run
    def held_run(command, *args, **kwargs):
        made = make_file(command, *args, **kwargs)
        if '--out' in command and hold_excel.exists():
            with hold_excel.open('a', encoding='utf-8') as waiting: waiting.write('waiting\n')
            limit = time.monotonic() + 60
            while hold_excel.exists():
                if time.monotonic() > limit: raise RuntimeError('the held Excel run was never let go')
                time.sleep(0.05)
        return made
    webapp.subprocess = types.SimpleNamespace(**{**vars(webapp.subprocess), 'run': held_run})
    # A refused Confirm looks for the words at fault until it has them, so a slow computer finds them too. While this file is
    # beside the scenario its time is up at once.
    words_time_is_up = scenario_path.parent / 'words-time-is-up'
    class OwnerUatHandler(HarnessHandler):
        def do_POST(self):
            webapp.CLASHING_WORDS_MAX_SECONDS = -1 if words_time_is_up.exists() else 600
            webapp.MAX_DRAFT_PDF_PAGES = 1000 if before_page_limit.exists() else page_limit
            vars(webapp).update(rules)
            for flag, earlier in earlier_rules.items():
                if (scenario_path.parent / flag).exists():
                    vars(webapp).update(earlier)
            super().do_POST()

    clock = HarnessClock()
    server = webapp.ThreadingHTTPServer(("127.0.0.1", 0), OwnerUatHandler)
    server.internal_auth = webapp.InternalAuthState(clock=clock)
    server.harness_clock = clock
    host, port = server.server_address
    base_url = f"http://{host}:{port}"
    print(base_url, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
