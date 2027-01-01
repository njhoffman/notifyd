import json
import time
from pathlib import Path

import pytest

from notifyd.config import ConfigError, load_config
from notifyd.history import History
from notifyd.model import CLOSED, DISMISSED, EXPIRED, UNDEFINED


def kinds(events):
    return [e['event'] for e in events]


def test_new_notifications_get_increasing_ids_and_show(make_manager):
    m, _s, renderer, events, _c, _a = make_manager()
    first = m.notify('a', summary='one')
    second = m.notify('a', summary='two')
    assert (first, second) == (1, 2)
    assert renderer.calls == [('show', 1), ('show', 2)]
    assert m.displayed == [2, 1]   # newest first
    assert kinds(events) == ['shown', 'shown']


def test_expires_after_its_timeout(make_manager):
    m, s, renderer, events, closed, _a = make_manager('timeout: 5s')
    nid = m.notify('a', summary='x')
    s.advance(4999)
    assert m.displayed == [nid]
    s.advance(1)
    assert m.displayed == []
    assert closed == [(nid, EXPIRED)]
    assert ('close', nid) in renderer.calls
    assert kinds(events)[-1] == 'expired'


def test_replaces_id_keeps_the_id_and_restarts_the_clock(make_manager):
    m, s, renderer, events, closed, _a = make_manager('timeout: 5s')
    nid = m.notify('a', summary='one')
    s.advance(4000)
    again = m.notify('a', replaces_id=nid, summary='two')
    assert again == nid
    assert renderer.calls[-1] == ('update', nid)
    assert m.active[nid].summary == 'two'
    s.advance(4000)
    assert closed == []           # the replacement got a fresh 5s
    s.advance(1000)
    assert closed == [(nid, EXPIRED)]
    assert kinds(events) == ['shown', 'replaced', 'expired']


def test_replaces_id_of_a_closed_notification_is_kept(make_manager):
    m, _s, renderer, events, _c, _a = make_manager()
    nid = m.notify('a', summary='one')
    other = m.notify('a', summary='other')
    m.close(nid)
    assert m.notify('a', replaces_id=nid, summary='two') == nid       # as the spec (and dunst) return it
    assert m.active[nid].summary == 'two' and m.displayed == [nid, other]
    assert renderer.calls[-1] == ('show', nid)
    assert kinds(events)[-1] == 'shown'
    assert m.notify('a', summary='new') == other + 1                  # the counter is not disturbed


def test_replaces_id_that_was_never_issued_gets_a_new_id(make_manager):
    m, *_ = make_manager()
    first = m.notify('a', summary='one')
    assert m.notify('a', replaces_id=500, summary='two') == first + 1   # 500 would collide with a later id
    assert m.notify('a', replaces_id=-3, summary='three') == first + 2


def test_replaces_id_and_stack_tag_pointing_at_different_ones(make_manager):
    m, *_ = make_manager()
    tagged = m.notify('a', summary='vol', hints={'x-dunst-stack-tag': 'vol'})
    plain = m.notify('a', summary='plain')
    assert m.notify('a', replaces_id=plain, summary='both', hints={'x-dunst-stack-tag': 'vol'}) == plain
    assert m.active[plain].summary == 'both' and tagged not in m.active     # the id wins, one keeps the tag
    assert m.displayed == [plain]


def test_stack_tag_replaces_within_the_same_app(make_manager):
    m, *_ = make_manager()
    vol = m.notify('Volume', summary='10%', hints={'x-dunst-stack-tag': 'vol'})
    assert m.notify('Volume', summary='20%', hints={'x-dunst-stack-tag': 'vol'}) == vol
    assert m.notify('Volume', summary='30%', hints={'x-canonical-private-synchronous': 'vol'}) == vol
    assert m.notify('Other', summary='x', hints={'x-dunst-stack-tag': 'vol'}) != vol
    assert m.active[vol].summary == '30%'


def test_rule_timeout_overrides_sender(make_manager):
    m, s, _r, _e, closed, _a = make_manager('rules:\n  - match: {app: MPD}\n    timeout: 12s\n')
    nid = m.notify('MPD', summary='song', timeout=5000)
    s.advance(11000)
    assert closed == []
    s.advance(1000)
    assert closed == [(nid, EXPIRED)]


def test_never_expiring(make_manager):
    m, s, _r, _e, closed, _a = make_manager()
    m.notify('a', summary='sticky', timeout=0)
    m.notify('a', summary='critical', hints={'urgency': 2})
    s.advance(10 ** 9)
    assert closed == []


def test_hover_holds_the_clock_and_leaving_resumes_it(make_manager):
    m, s, _r, _e, closed, _a = make_manager('timeout: 5s')
    nid = m.notify('a', summary='x')
    s.advance(3000)
    m.hold(nid)
    s.advance(60000)
    assert closed == []
    m.release(nid)
    s.advance(1999)
    assert closed == []
    s.advance(1)
    assert closed == [(nid, EXPIRED)]


def test_leaving_right_before_expiry_still_gives_a_second(make_manager):
    m, s, _r, _e, closed, _a = make_manager('timeout: 5s')
    nid = m.notify('a', summary='x')
    s.advance(4990)
    m.hold(nid)
    m.release(nid)
    s.advance(999)
    assert closed == []
    s.advance(1)
    assert closed == [(nid, EXPIRED)]


def test_waiting_queue_when_the_screen_is_full(make_manager):
    m, s, _renderer, events, _c, _a = make_manager('max-visible: 2\ntimeout: 5s')
    a = m.notify('x', summary='a')
    b = m.notify('x', summary='b')
    c = m.notify('x', summary='c')
    assert m.displayed == [b, a] and m.waiting == [c]
    assert kinds(events)[-1] == 'waiting'
    m.close(a, DISMISSED)
    assert m.displayed == [c, b] and m.waiting == []
    s.advance(5000)    # c's clock started when it was shown, with b's
    assert m.displayed == []


def test_close_reasons_and_signals(make_manager):
    m, _s, _r, events, closed, _a = make_manager()
    nid = m.notify('a', summary='x')
    assert m.close(nid, CLOSED) is True
    assert m.close(nid, CLOSED) is False      # already gone
    assert closed == [(nid, CLOSED)]
    assert kinds(events)[-1] == 'closed'


def test_actions_invoke_and_close_unless_resident(make_manager):
    m, _s, _r, _e, closed, actions = make_manager()
    nid = m.notify('displayd', summary='x', actions=['change', 'Change layout'])
    m.invoke(nid, 'change')
    assert actions == [(nid, 'change')]
    assert closed == [(nid, DISMISSED)]
    resident = m.notify('a', summary='y', actions=['go', 'Go'], hints={'resident': True})
    m.invoke(resident, 'go')
    assert resident in m.active


def test_clicks_follow_config(make_manager):
    m, _s, _r, _e, closed, actions = make_manager()
    plain = m.notify('a', summary='x')
    m.click(plain, 'right')                    # default-action without actions: dismiss
    assert closed == [(plain, DISMISSED)]
    with_default = m.notify('a', summary='y', actions=['default', 'Open', 'other', 'Other'])
    m.click(with_default, 'right')
    assert actions == [(with_default, 'default')]
    one, two = m.notify('a', summary='1'), m.notify('a', summary='2')
    m.click(one, 'middle')                     # dismiss-all
    assert m.displayed == [] and two not in m.active


def test_skip_is_logged_kept_in_history_and_closed_after_reply(make_manager):
    m, s, renderer, events, closed, _a = make_manager('rules:\n  - match: {app: spam}\n    skip: true\n')
    nid = m.notify('spam', summary='buy')
    assert renderer.calls == [] and nid not in m.active
    assert kinds(events) == ['suppressed']
    assert closed == []
    s.advance(0)
    assert closed == [(nid, EXPIRED)]
    assert m.history[-1]['closed'] == 'suppressed'


def test_pause_holds_back_all_but_critical_and_replays(make_manager):
    m, _s, _renderer, events, _c, _a = make_manager()
    m.pause(True)
    low = m.notify('a', summary='later')
    critical = m.notify('a', summary='now', hints={'urgency': 2})
    assert m.displayed == [critical]
    assert m.held_back == [low]
    m.pause(False)
    assert m.displayed == [low, critical]
    assert 'queued' in kinds(events) and 'resumed' in kinds(events)


def test_history_keeps_closed_notifications_except_transient_and_opted_out(make_manager):
    m, *_ = make_manager('history: {size: 2}\nrules:\n  - match: {app: secret}\n    history: {keep: false}\n')
    for name in ('a', 'b', 'c'):
        m.close(m.notify(name, summary=name), DISMISSED)
    m.close(m.notify('t', summary='t', hints={'transient': True}))
    m.close(m.notify('secret', summary='s'))
    assert [e['app'] for e in m.history] == ['b', 'c']
    assert m.history[-1]['closed'] == 'dismissed'


def test_reload_swaps_config_for_new_notifications(make_manager):
    m, *_ = make_manager('timeout: 5s')
    m.reload(load_config(text='timeout: 9s\nhistory: {size: 3}'))
    assert m.active.get(m.notify('a', summary='x')).timeout == 9000
    assert m.history.maxlen == 3


def test_closing_several_shows_no_waiting_one_that_closes_too(make_manager):
    manager, _, renderer, _, closed, _ = make_manager('max-visible: 1')
    for i, app in enumerate(('a', 'a', 'a', 'b')):
        manager.notify(app, summary=f'x{i}')
    assert manager.close_matching({'app': 'a'}) == 3
    assert [call for call in renderer.calls if call[0] == 'show'] == [('show', 1), ('show', 4)]   # not 2 and 3
    assert manager.displayed == [4] and manager.waiting == []
    manager.notify('b', summary='y')
    manager.close_all()
    assert ('show', 5) not in renderer.calls and len(closed) == 5 and not manager.active


def test_close_all_counts(make_manager):
    m, *_ = make_manager('max-visible: 1')
    for index in range(3):
        m.notify('a', summary=f'x{index}')
    assert m.close_all() == 3
    assert m.active == {}


def test_identical_notifications_stack_with_a_count(make_manager):
    m, _s, _renderer, events, _c, _a = make_manager()
    first = m.notify('mail', summary='New mail', body='from bob')
    assert m.notify('mail', summary='New mail', body='from bob') == first
    assert m.notify('mail', summary='New mail', body='from bob') == first
    assert m.active[first].duplicates == 3
    assert events[-1]['event'] == 'replaced' and events[-1]['reason'] == 'duplicate x3'
    assert m.notify('mail', summary='New mail', body='from alice') != first
    assert m.notify('mail', summary='New mail', body='from bob', hints={'urgency': 2}) != first


def test_duplicate_stacking_can_be_turned_off(make_manager):
    m, *_ = make_manager('stack-duplicates: false')
    assert m.notify('a', summary='x') != m.notify('a', summary='x')


def test_modes_are_matched_by_rules(make_manager):
    m, _s, _renderer, events, _c, _a = make_manager(
        'rules:\n  - match: {mode: dnd, urgency: [low, normal]}\n    skip: true\n')
    assert m.notify('a', summary='before') in m.active
    assert m.set_mode('dnd') == 'dnd'
    hidden = m.notify('a', summary='during')
    assert hidden not in m.active and events[-1]['event'] == 'suppressed'
    assert m.notify('a', summary='urgent', hints={'urgency': 2}) in m.active
    m.set_mode('normal')
    assert m.notify('a', summary='after') in m.active
    assert [e['message'] for e in events if e['event'] == 'mode'] == ['dnd', 'normal']
    assert m.status()['mode'] == 'normal'


def test_a_mode_hides_the_open_ones_it_skips(make_manager):
    m, scheduler, _r, events, closed, _a = make_manager(
        'max-visible: 3\ntimeout: 10s\nrules:\n'
        '  - match: {mode: focus, app: [chat, mail]}\n    skip: true\n'
        '  - match: {mode: focus, app: other}\n    width: 222\n')
    timed = m.notify('chat', summary='timed')
    stays = m.notify('chat', summary='stays', timeout=0)
    other = m.notify('other', summary='other', timeout=0)
    waits = m.notify('mail', summary='waits', timeout=0)
    snoozed = m.notify('mail', summary='snoozed', timeout=0)
    m.snooze(snoozed, 60)
    mine = m.notify('mail', summary='by hand', timeout=0)
    m.hide(mine)
    scheduler.advance(6000)
    m.set_mode('focus')
    assert m.displayed == [other] and sorted(m.hidden) == sorted([timed, stays, waits, mine]) and closed == []
    assert m.active[other].settings['width'] == 222
    assert 'shown' not in [e['event'] for e in events if e.get('n') and e['n']['id'] == waits]
    scheduler.advance(4500)
    assert timed not in m.active                                        # its time ran on
    m.notify('chat', replaces_id=stays, summary='critical or not', extra={'skip': False})
    assert stays in m.displayed                                         # an update the mode lets through
    m.unsnooze(snoozed)
    assert snoozed in m.hidden                                          # back from its snooze, but skipped
    m.set_mode('normal')
    assert waits in m.displayed and snoozed in m.active and snoozed not in m.hidden
    assert m.hidden == [mine] and m.active[other].settings.get('width') != 222
    m.set_mode('focus')
    m.unhide(waits)                                                     # shown by hand: that wins
    m.hide(waits)
    m.set_mode('normal')
    assert waits in m.hidden and m.mode_skips == set()


def test_held_back_ones_a_mode_skips_wait_for_its_end(make_manager):
    m, *_ = make_manager('rules: [{match: {mode: focus}, skip: true}]')
    m.pause(True)
    nid = m.notify('a', summary='x', timeout=0)
    m.set_mode('focus')
    assert m.held_back == [nid]
    m.pause(False)
    assert m.displayed == [] and m.hidden == [nid]
    m.set_mode('normal')
    assert m.displayed == [nid] and m.hidden == []


def test_history_persists_across_managers(make_manager, tmp_path):
    from notifyd.history import History
    from notifyd.manager import Manager
    path = tmp_path / 'state' / 'history.jsonl'
    m, *_ = make_manager('history: {size: 3}')
    m.history = History(3, path)
    for name in 'abcdefgh':
        m.close(m.notify(name, summary=name), DISMISSED)
    again = Manager(m.config, m.log, m.scheduler, history_path=path)
    assert [e['app'] for e in again.history] == ['f', 'g', 'h']
    assert len(path.read_text().splitlines()) <= 6    # compacted, never more than twice the size


def test_history_file_survives_a_torn_line(tmp_path):
    from notifyd.history import History
    path = tmp_path / 'h.jsonl'
    path.write_text('{"id": 1, "app": "a"}\n{"id": 2, "app": "b"\n')
    assert [e['app'] for e in History(10, path)] == ['a']


def test_listing_shows_open_notifications(make_manager):
    m, *_ = make_manager('max-visible: 1')
    one = m.notify('a', summary='one')
    two = m.notify('a', summary='two')
    assert [(e['id'], e['state']) for e in m.listing()] == [(one, 'shown'), (two, 'waiting')]


def test_rule_buttons_run_commands_instead_of_signalling(make_manager):
    m, _s, _r, _e, closed, actions = make_manager(
        'rules:\n  - match: {app: MPD}\n    buttons: [{label: Next, run: mpc next}, {label: Love, run: love}]\n')
    nid = m.notify('MPD', summary='song', actions=['default', 'Open'])
    assert m.active[nid].actions == [('default', 'Open'), ('notifyd-button-0', 'Next'), ('notifyd-button-1', 'Love')]
    m.invoke(nid, 'notifyd-button-0')
    assert m.ran == [('button', 'mpc next', nid)]
    assert actions == []                       # the sender never asked for this action
    assert closed == [(nid, DISMISSED)]


def test_run_command_for_every_match_even_skipped(make_manager):
    m, *_ = make_manager('rules:\n  - match: {app: log-me}\n    run: logger notified\n    skip: true\n')
    nid = m.notify('log-me', summary='x')
    m.notify('other', summary='y')
    assert m.ran == [('run', 'logger notified', nid)]


def test_sounds_from_hints_and_rules(make_manager):
    m, *_ = make_manager('rules:\n  - match: {app: quiet}\n    sound: false\n'
                         '  - match: {app: loud}\n    sound: bell\n')
    m.notify('a', summary='1', hints={'sound-name': 'message-new-instant'})
    m.notify('a', summary='2', hints={'sound-file': '/x/ding.oga', 'sound-name': 'ignored'})
    m.notify('a', summary='3', hints={'sound-name': 'x', 'suppress-sound': True})
    m.notify('quiet', summary='4', hints={'sound-name': 'x'})
    m.notify('loud', summary='5', hints={'suppress-sound': True})
    m.notify('a', summary='6')
    assert m.sounds == ['message-new-instant', '/x/ding.oga', 'bell']


def test_idle_user_keeps_notifications(make_manager):
    m, s, _r, _e, closed, _a = make_manager('timeout: 5s\nidle-threshold: 1m')
    nid = m.notify('a', summary='x')
    m.idle_ms[0] = 120000                      # away for two minutes
    s.advance(60000)
    assert closed == [] and nid in m.displayed
    m.idle_ms[0] = 500                         # back
    s.advance(2000)
    assert closed == [(nid, EXPIRED)]


def test_idle_threshold_off_by_default(make_manager):
    m, s, _r, _e, closed, _a = make_manager('timeout: 5s')
    nid = m.notify('a', summary='x')
    m.idle_ms[0] = 10 ** 9
    s.advance(5000)
    assert closed == [(nid, EXPIRED)]


def test_pop_shows_a_closed_notification_again(make_manager):
    m, *_ = make_manager()
    first = m.notify('mail', summary='one', hints={'urgency': 2, 'category': 'email'})
    m.close(first, DISMISSED)
    second = m.notify('mail', summary='two')
    m.close(second, DISMISSED)
    again = m.pop()
    assert m.active[again].summary == 'two'
    older = m.pop(first)
    assert m.active[older].summary == 'one' and m.active[older].urgency_name == 'critical'
    assert m.active[older].category == 'email'
    assert m.pop(999) == 0


def test_mode_is_remembered(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.set_mode('dnd')
    again, *_ = make_manager(state_path=state)
    assert again.mode == 'dnd'
    state.write_text('not json')
    assert make_manager(state_path=state)[0].mode == 'normal'


def test_bad_buttons_and_run_are_config_errors():
    import pytest

    from notifyd.config import ConfigError
    for text in ('buttons: [Next]', 'buttons: [{label: Next}]', 'run: [a]', 'sound: 3'):
        with pytest.raises(ConfigError):
            load_config(text=text)


def test_forget_and_ids_continue_after_kept_history(make_manager, tmp_path):
    from notifyd.history import History
    from notifyd.manager import Manager
    path = tmp_path / 'h.jsonl'
    m, _s, _r, events, *_ = make_manager()
    m.history = History(10, path)
    for name in 'abc':
        m.close(m.notify(name, summary=name), DISMISSED)
    assert m.forget(2) == 1
    assert [e['app'] for e in m.history] == ['a', 'c']
    assert events[-1]['event'] == 'history'
    assert m.forget(99) == 0
    again = Manager(m.config, m.log, m.scheduler, history_path=path)
    assert [e['app'] for e in again.history] == ['a', 'c']
    assert again.notify('d', summary='d') == 4          # after the highest kept id
    assert again.forget() == 2 and path.read_text() == ''


def test_group_by_app_counts_and_keeps_the_latest(make_manager):
    m, _s, _r, events, *_ = make_manager('rules:\n  - match: {app: chat}\n    group-by: [app]\n')
    first = m.notify('chat', summary='alice', body='hi')
    assert m.notify('chat', summary='bob', body='yo') == first
    assert m.active[first].summary == 'bob' and m.active[first].duplicates == 2
    assert events[-1]['reason'] == 'grouped x2'
    assert m.notify('mail', summary='x') != m.notify('mail', summary='y')   # not grouped without the rule


def test_group_by_validation():
    import pytest

    from notifyd.config import ConfigError
    assert load_config(text='group-by: app').settings['group-by'] == ['app']
    with pytest.raises(ConfigError):
        load_config(text='group-by: [colour]')


def test_sender_is_kept_in_the_history(make_manager):
    manager, scheduler, *_ = make_manager('timeout: 1s')
    nid = manager.notify('Spotify', summary='song', sender={'pid': 7, 'process': 'spotify'},
                         hints={'desktop-entry': 'spotify'})
    plain = manager.notify('x', summary='no sender')
    scheduler.advance(1000)
    entries = {e['id']: e for e in manager.history}
    assert entries[nid]['sender'] == {'pid': 7, 'process': 'spotify', 'desktop_entry': 'spotify'}
    assert 'sender' not in entries[plain]


def test_invalid_markup_is_logged_as_a_warning(make_manager):
    m, _s, _r, events, _c, _a = make_manager()
    m.notify('a', summary='ok', body='<agent-message from="x">report</agent-message>')
    m.notify('a', summary='<b>fine</b>', body='a < b')
    warns = [e for e in events if e['event'] == 'warn']
    assert len(warns) == 1
    assert warns[0]['message'].startswith('#1 body is not valid markup, shown as typed: ')


def test_plain_markup_setting_logs_no_warning(make_manager):
    m, _s, _r, events, _c, _a = make_manager('markup: plain')
    m.notify('a', summary='<b>broken')
    assert 'warn' not in kinds(events)


def test_a_renderer_failure_on_show_closes_it_and_frees_the_slot(make_manager):
    m, s, renderer, events, closed, _a = make_manager('max-visible: 1\ntimeout: 5s')
    real_show = renderer.show

    def show(n):
        if n.summary == 'bad':
            raise ValueError('invalid literal for int()')
        real_show(n)
    renderer.show = show
    bad = m.notify('a', summary='bad')
    assert closed == [(bad, UNDEFINED)]
    assert m.displayed == [] and bad not in m.active and bad not in m.timers
    assert m.history.entries[-1]['id'] == bad
    assert any(e['event'] == 'error' and f'#{bad} could not be drawn (show): ValueError' in e['message']
               for e in events)
    good = m.notify('a', summary='good')                  # the slot max-visible gave the bad one is free
    assert m.displayed == [good]
    s.advance(5000)
    assert closed[-1] == (good, EXPIRED)


def test_a_renderer_failure_on_update_or_close_keeps_the_manager_consistent(make_manager):
    m, s, renderer, events, closed, _a = make_manager('timeout: 5s')
    nid = m.notify('a', summary='one')
    renderer.update = renderer.close = lambda _x: (_ for _ in ()).throw(RuntimeError('gone'))
    assert m.notify('a', replaces_id=nid, summary='two') == nid
    assert m.active[nid].summary == 'two' and nid in m.timers      # the timer restarted anyway
    s.advance(5000)
    assert closed == [(nid, EXPIRED)] and m.displayed == []
    assert [e['message'].split(':')[0] for e in events if e['event'] == 'error'] == [
        f'#{nid} could not be drawn (update)', f'#{nid} could not be drawn (close)']


SONG_RULE = 'rules:\n- match: {app: player}\n  run: echo hi\n  buttons: [{label: Skip, run: skip}]\n'


def test_held_back_notifications_and_pause_survive_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, _s, _r, _e, closed, _a = make_manager(SONG_RULE, state_path=state)
    m.pause(True)
    first = m.notify('player', summary='song', body='<b>artist</b>', app_icon='music', actions=['play', 'Play'],
                     hints={'category': 'x', 'image-data': (1, 1, 3, False, 8, 3, b'abc'), 'urgency': 1},
                     sender={'process': 'musicman'})
    m.notify('chat', summary='hi')
    assert m.ran == [('run', 'echo hi', first)]
    m.scheduler.advance(100)                                       # a burst of held ones is saved once, soon
    saved = json.loads(state.read_text())
    assert saved['paused'] is True and [h['summary'] for h in saved['held']] == ['song', 'hi']
    assert 'image-data' not in saved['held'][0]['hints']          # bytes are not kept
    assert saved['held'][0]['actions'] == [['play', 'Play']]       # the rule's button comes back from the rule
    received = m.active[first].received
    assert m.shutdown() == 0
    assert sorted(closed) == [(1, UNDEFINED), (2, UNDEFINED)]
    assert len(m.history) == 0                                     # not closed into history: they come back

    again, _s2, renderer, _e2, _c2, _a2 = make_manager(SONG_RULE, state_path=state)
    assert again.paused is True
    held = [again.active[nid] for nid in again.held_back]
    assert [(n.app, n.summary, n.body, n.app_icon) for n in held] == [
        ('player', 'song', '<b>artist</b>', 'music'), ('chat', 'hi', '', '')]
    assert held[0].actions == [('play', 'Play'), ('notifyd-button-0', 'Skip')]
    assert held[0].sender == {'process': 'musicman'} and held[0].received == received
    assert held[0].hints['category'] == 'x'
    assert again.ran == []                                          # run: is not repeated
    assert renderer.calls == []
    again.pause(False)
    assert len(again.displayed) == 2
    assert json.loads(state.read_text()) == {'mode': 'normal', 'paused': False, 'held': [], 'missed': 0,
                                             'paused_until': None, 'mode_until': None, 'mode_after': None,
                                             'rules': {}, 'schedule': {}, 'inhibited': False, 'next_id': again.next_id,
                                             'snoozed': [], 'hidden': [], 'hidden_apps': [], 'hidden_until': {},
                                             'seen_at': again.seen_at}


def test_a_held_one_closed_while_paused_leaves_the_saved_queue(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.pause(True)
    nid = m.notify('a', summary='one')
    m.notify('a', summary='two')
    m.close(nid)
    assert [h['summary'] for h in json.loads(state.read_text())['held']] == ['two']


def test_an_update_of_a_held_one_is_saved_and_critical_shows(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.pause(True)
    nid = m.notify('a', summary='old')
    other = m.notify('a', summary='other')
    m.notify('a', summary='new', replaces_id=nid)
    assert [h['summary'] for h in json.loads(state.read_text())['held']] == ['new', 'other']
    assert m.notify('a', summary='urgent', replaces_id=other, hints={'urgency': 2}) == other
    assert m.held_back == [nid] and m.displayed == [other]           # critical: shown while paused
    assert [h['summary'] for h in json.loads(state.read_text())['held']] == ['new']
    m.set_locked(True)
    m.notify('a', summary='locked', replaces_id=nid, hints={'urgency': 2})
    assert m.held_back == [nid, other]                                # the lock holds critical ones too


def test_a_deferred_one_updated_to_critical_shows(make_manager):
    m, _s, _r, _e, _state = fullscreen_manager(make_manager)
    nid = m.notify('a', summary='one')
    assert m.deferred == [nid]
    m.notify('a', summary='now', replaces_id=nid, hints={'urgency': 2})
    assert m.deferred == [] and m.displayed == [nid]


def test_a_damaged_state_file_restores_what_it_can(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    state.write_text(json.dumps({'mode': 'focus', 'paused': True,
                                 'held': [{'summary': 'ok'}, 'junk', {'summary': 'bad', 'timeout': 'soon'}]}))
    m, _s, _r, events, _c, _a = make_manager(state_path=state)
    assert m.paused and m.mode == 'focus'
    assert [m.active[nid].summary for nid in m.held_back] == ['ok']
    assert any(e['event'] == 'warn' and 'could not be restored' in e['message'] for e in events)


def test_not_paused_at_shutdown_restores_nothing(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.notify('a', summary='shown')
    m.shutdown()
    again, *_ = make_manager(state_path=state)
    assert not again.paused and again.held_back == [] and again.active == {}


def image_data(width=80, height=40):
    return (width, height, width * 3, False, 8, 3, bytes(width * height * 3))


POP_RULES = 'rules:\n- match: {process: musicman}\n  run: notify-hook\n  sound: bell\n  markup: plain\n'


def test_history_keeps_icon_image_markup_and_a_thumbnail(make_manager, tmp_path):
    thumbs = tmp_path / 'thumbs'
    m, *_ = make_manager(POP_RULES + 'image: {size: 32}\n', thumbs_path=thumbs)
    sender = {'process': 'musicman', 'parent': 'bash', 'desktop_entry': 'musicman'}
    a = m.notify('Spotify', summary='<b>Song</b>', app_icon='spotify', hints={'image-data': image_data()},
                 sender=sender)
    b = m.notify('chat', summary='hi', hints={'image-path': '/tmp/avatar.png'})
    m.close(a)
    m.close(b)
    first, second = m.history.entries
    assert first['app_icon'] == 'spotify' and first['markup'] == 'plain' and first['sender'] == sender
    assert Path(first['thumb']).parent == thumbs and Path(first['thumb']).name.startswith(f'{a}-')
    from gi.repository import GdkPixbuf
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(first['thumb'])
    assert (pixbuf.get_width(), pixbuf.get_height()) == (64, 32)          # twice image.size, aspect kept
    assert oct(Path(first['thumb']).stat().st_mode & 0o777) == '0o600'
    assert second['image'] == '/tmp/avatar.png' and 'thumb' not in second and 'markup' not in second


def test_pop_brings_back_icon_image_and_sender_without_run_or_sound(make_manager, tmp_path):
    m, *_ = make_manager(POP_RULES, thumbs_path=tmp_path / 'thumbs')
    nid = m.notify('Spotify', summary='Song', app_icon='spotify', hints={'image-data': image_data()},
                   sender={'process': 'musicman', 'desktop_entry': 'musicman'})
    assert m.ran == [('run', 'notify-hook', nid)] and m.sounds == ['bell']
    m.close(nid)
    again = m.pop(nid)
    n = m.active[again]
    assert n.app_icon == 'spotify' and n.hints['image-path'] == m.history.entries[0]['thumb']
    assert n.sender['process'] == 'musicman' and n.hints['desktop-entry'] == 'musicman'
    assert n.settings['markup'] == 'plain'                                # sender rules match again
    assert m.ran == [('run', 'notify-hook', nid)] and m.sounds == ['bell']  # but stay quiet


def test_history_keeps_the_title_end_for_center_cards_and_pop(make_manager):
    m, *_ = make_manager('')
    end = '<span foreground="#ff8fc7">h</span> 4.5'
    nid = m.notify('musicman', summary='Song', hints={'x-notifyd-title-end': end})
    plain = m.notify('chat', summary='hi', hints={'x-notifyd-title-end': '  '})
    m.close(nid)
    m.close(plain)
    entry, other = m.history.entries
    assert entry['title_end'] == end and 'title_end' not in other
    assert m.entry_notification(entry).title_end == end
    assert m.active[m.pop(nid)].title_end == end


def test_thumbnails_go_with_their_history_entries(make_manager, tmp_path):
    thumbs = tmp_path / 'thumbs'
    m, *_ = make_manager('history: {size: 2}', thumbs_path=thumbs)
    ids = []
    for i in range(3):
        nid = m.notify('a', summary=f's{i}', hints={'image-data': image_data(4, 4)})
        m.close(nid)
        ids.append(nid)
    kept = {e['id']: e['thumb'] for e in m.history}
    assert sorted(p.name for p in thumbs.iterdir()) == sorted(Path(t).name for t in kept.values())   # s0 fell out
    assert set(kept) == {ids[1], ids[2]}
    popped = m.pop(ids[1])
    m.close(popped)                                     # its entry points at ids[1]'s thumbnail
    assert m.history.entries[-1]['image'] == kept[ids[1]]
    assert Path(kept[ids[1]]).exists()                # kept: the popped entry still shows it
    m.forget()
    assert Path(kept[ids[1]]).exists()                # as long as it can be undone
    m.close(m.notify('a', summary='x'))
    m.forget()
    m.close(m.notify('a', summary='y'))
    assert list(thumbs.iterdir()) == []


def test_malformed_image_data_makes_no_thumbnail(make_manager, tmp_path):
    m, *_ = make_manager(thumbs_path=tmp_path / 'thumbs')
    nid = m.notify('a', summary='s', hints={'image-data': (10, 10, 4000000, False, 8, 3, bytes(400))})
    m.close(nid)
    assert 'thumb' not in m.history.entries[-1]


def test_edge_newlines_and_spaces_are_dropped_inner_ones_kept(make_manager):
    m, *_ = make_manager()
    nid = m.notify('a', summary='\n  Title \n', body='\n\nline one\n\nline two\n\n  ')
    n = m.active[nid]
    assert n.summary == 'Title' and n.body == 'line one\n\nline two'
    assert m.active[m.notify('a', summary='\n', body=' ')].body == ''


def test_previews_have_no_side_effects(make_manager):
    from notifyd.daemon import PREVIEW_EXTRA
    m, *_ = make_manager('rules:\n- match: {app: musicman}\n  run: hook\n  sound: bell\n'
                         '  buttons: [{label: Skip, run: skip}]\n')
    nid = m.notify('musicman', summary='sample', extra={**PREVIEW_EXTRA, 'preset': 'deadd'})
    n = m.active[nid]
    assert m.ran == [] and m.sounds == [] and n.actions == []
    assert n.timeout == 15000 and n.settings['preset'] == 'deadd'
    m.close(nid)
    assert len(m.history) == 0


def test_invoking_a_key_it_never_offered_does_nothing(make_manager):
    m, _s, _r, events, closed, actions = make_manager()
    nid = m.notify('a', summary='x', actions=['play', 'Play'])
    assert m.invoke(nid, 'typo') is False
    assert actions == [] and closed == [] and nid in m.active and 'action' not in kinds(events)
    assert m.invoke(nid, 'play') is True
    assert actions == [(nid, 'play')]


def fullscreen_manager(make_manager, text='fullscreen: delay'):
    m, s, renderer, events, _closed, _a = make_manager(text)
    state = [True]
    renderer.fullscreen = lambda: state[0]
    return m, s, renderer, events, state


def test_fullscreen_delay_waits_then_shows_in_order(make_manager):
    m, s, _renderer, events, state = fullscreen_manager(make_manager)
    first = m.notify('a', summary='one')
    second = m.notify('a', summary='two')
    urgent = m.notify('a', summary='critical', hints={'urgency': 2})
    assert m.displayed == [urgent] and m.deferred == [first, second]       # critical ones always show
    assert [e.get('reason') for e in events if e['event'] == 'queued'] == ['fullscreen', 'fullscreen']
    assert {e['id']: e['state'] for e in m.listing()}[first] == 'fullscreen'
    assert m.status()['deferred'] == 2
    s.advance(3000)                                                       # still fullscreen: still waiting
    assert m.deferred == [first, second]
    state[0] = False
    s.advance(1000)
    assert m.deferred == [] and m.displayed == [second, first, urgent]   # newest on top, as usual


def test_fullscreen_show_is_the_default(make_manager):
    m, _s, _r, _e, _state = fullscreen_manager(make_manager, '')
    nid = m.notify('a', summary='one')
    assert m.displayed == [nid] and m.active[nid].fullscreen is True


def test_fullscreen_rule_and_match_field(make_manager):
    m, _s, _r, _e, state = fullscreen_manager(
        make_manager, 'rules:\n- match: {app: game-chat}\n  fullscreen: delay\n'
                      '- match: {fullscreen: true}\n  timeout: 2s\n')
    chat = m.notify('game-chat', summary='hi')
    other = m.notify('mail', summary='new')
    assert m.deferred == [chat] and m.displayed == [other]
    assert m.active[other].timeout == 2000                               # matched on fullscreen
    state[0] = False
    assert m.active[m.notify('mail', summary='later')].timeout != 2000


def test_fullscreen_then_paused_moves_to_held_back(make_manager):
    m, s, _r, _e, state = fullscreen_manager(make_manager)
    nid = m.notify('a', summary='one')
    m.pause(True)
    state[0] = False
    s.advance(1000)
    assert m.held_back == [nid] and m.deferred == [] and m.displayed == []


def test_fullscreen_deferred_ones_close_with_close_all(make_manager):
    m, s, _r, _e, state = fullscreen_manager(make_manager)
    m.notify('a', summary='one')
    assert m.close_all() == 1 and m.deferred == [] and m.active == {}
    state[0] = False
    s.advance(1000)                                                       # the pending check finds nothing


def test_fullscreen_check_failure_shows_it(make_manager):
    m, _s, renderer, events, _c, _a = make_manager('fullscreen: delay')
    renderer.fullscreen = lambda: 1 / 0
    nid = m.notify('a', summary='one')
    assert m.displayed == [nid]
    assert any(e['event'] == 'warn' and 'fullscreen check' in e['message'] for e in events)


def test_locked_holds_everything_and_unlock_shows_it(make_manager):
    m, _s, _r, events, _c, _a = make_manager()
    m.set_locked(True)
    normal = m.notify('a', summary='one')
    urgent = m.notify('a', summary='two', hints={'urgency': 2})     # critical ones too, unlike pause
    assert m.displayed == [] and m.held_back == [normal, urgent]
    assert [e.get('reason') for e in events if e['event'] == 'queued'] == ['locked', 'locked']
    m.set_locked(False)
    assert m.held_back == [] and m.displayed == [urgent, normal]
    assert [e['event'] for e in events if e['event'] in ('locked', 'unlocked')] == ['locked', 'unlocked']


def test_unlock_keeps_do_not_disturb(make_manager):
    m, *_ = make_manager()
    m.pause(True)
    m.set_locked(True)
    normal = m.notify('a', summary='one')
    urgent = m.notify('a', summary='two', hints={'urgency': 2})
    m.pause(False)                                                    # still locked: nothing shows
    assert m.displayed == []
    m.pause(True)
    m.set_locked(False)                                               # paused: only the critical one
    assert m.displayed == [urgent] and m.held_back == [normal] and m.paused
    m.pause(False)
    assert m.displayed == [normal, urgent]


def test_held_by_the_lock_at_shutdown_goes_to_history(make_manager, tmp_path):
    m, _s, _r, _e, closed, _a = make_manager(state_path=tmp_path / 'state.json')
    m.set_locked(True)
    nid = m.notify('a', summary='one')
    m.shutdown()
    assert closed == [(nid, UNDEFINED)] and m.history.entries[-1]['id'] == nid
    again, *_ = make_manager(state_path=tmp_path / 'state.json')
    assert again.active == {}


def test_ignore_close_keeps_it_open_when_the_app_closes_it(make_manager):
    m, _s, _r, events, closed, _a = make_manager('rules:\n- match: {app: chat}\n  ignore-close: true\n')
    kept = m.notify('chat', summary='new message')
    other = m.notify('mail', summary='new mail')
    assert m.sender_close(kept) is False and kept in m.displayed and closed == []
    assert [e['event'] for e in events][-1] == 'kept'
    assert m.sender_close(other) is True and closed == [(other, CLOSED)]
    assert m.close(kept) is True                                  # ctl close and the user still close it


def test_remaining_time_runs_and_freezes_while_hovered(make_manager):
    m, s, *_ = make_manager('timeout: 5s')
    nid = m.notify('a', summary='x')
    assert m.remaining(nid) == 5000
    s.advance(2000)
    assert m.remaining(nid) == 3000
    m.hold(nid)
    s.advance(10000)
    assert m.remaining(nid) == 3000
    m.release(nid)
    assert m.remaining(nid) == 3000
    never = m.notify('a', summary='y', timeout=0, extra={'timeout': 0})
    assert m.remaining(never) is None


def test_repeated_ids_keep_separate_entries_and_thumbnails(make_manager, tmp_path, monkeypatch):
    monkeypatch.setattr('notifyd.manager.time.time', lambda: 1795805359.279)   # both closes in one millisecond
    thumbs = tmp_path / 'thumbs'
    m, *_ = make_manager(thumbs_path=thumbs)
    first = m.notify('backdrop', summary='one', hints={'image-data': image_data(4, 4)})
    m.close(first)
    again = m.notify('backdrop', replaces_id=first, summary='two', hints={'image-data': image_data(4, 4)})
    assert again == first                                       # the sender reuses its id
    m.close(again)
    one, two = m.history.entries
    assert one['id'] == two['id'] and one['thumb'] != two['thumb'] and len(list(thumbs.iterdir())) == 2
    assert m.active[m.pop(entry=one)].summary == 'one'          # the entry asked for, not the newest
    assert m.forget(entry=one) == 1 and [e['summary'] for e in m.history][:1] == ['two']
    assert m.forget(entry=two) == 1
    m.close(m.notify('a', summary='x'))
    # two's, which can be undone, and one's, which is open again
    assert {p.name for p in thumbs.iterdir()} == {Path(e['thumb']).name for e in (one, two)}


def test_reload_restyles_open_notifications_but_keeps_their_clock(make_manager):
    m, s, _r, _e, _c, _a = make_manager('timeout: 5s\nrules:\n- match: {app: chat, summary: "/(?P<s>.*)/"}\n'
                                          '  run: hook\n  hide: [app-icon]\n  summary: "> {s}"\n')
    nid = m.notify('chat', summary='hi')
    n = m.active[nid]
    assert n.summary == '> hi' and n.settings['hide'] == ['app-icon'] and m.ran == [('run', 'hook', nid)]
    s.advance(2000)
    m.reload(load_config(text='timeout: 30s\nstyle: {background: red}\nrules:\n'
                              '- match: {app: chat, summary: "/(?P<s>.*)/"}\n  run: hook\n  hide: [time]\n'
                              '  summary: "> {s}"\n'))
    assert n.settings['hide'] == ['time'] and n.settings['style'] == {'background': 'red'}
    assert n.summary == '> hi'                                         # not rewritten twice
    assert m.ran == [('run', 'hook', nid)]                             # run: does not fire again
    assert m.remaining(nid) == 3000                                    # the clock goes on as it was


def test_a_rule_drops_actions_by_key_or_label(make_manager):
    m, *_ = make_manager('rules:\n'
                         '  - match: {app: Chromium}\n'
                         '    actions: {drop: [settings, /^mute/i]}\n'
                         '    buttons: [{label: Settings, run: "true"}]\n')
    nid = m.notify('Chromium', summary='x', actions=['default', 'Open', 'settings', 'Settings',
                                                     'mute-site', 'Mute this site', 'm', 'Mute all'])
    keys = [key for key, _label in m.active[nid].actions]
    assert keys == ['default', 'notifyd-button-0']       # by key, by /regex/ on key or label; buttons stay
    other = m.notify('Firefox', summary='y', actions=['settings', 'Settings'])
    assert [key for key, _ in m.active[other].actions] == ['settings']   # only where the rule matches
    m.invoke(nid, 'settings')                                           # a dropped action cannot be invoked
    assert nid in m.active


def test_run_on_receive_action_and_close(make_manager):
    m, scheduler, *_ = make_manager('rules:\n'
                                    '  - match: {app: chat}\n'
                                    '    run: log-it\n'
                                    '    run-on: [receive, action, close]\n'
                                    '  - match: {app: plain}\n'
                                    '    run: once\n')
    nid = m.notify('chat', summary='hi', actions=['reply', 'Reply'])
    m.invoke(nid, 'reply')                                              # an action, then it closes
    assert [what for what, _command, _id in m.ran] == ['run', 'run', 'run']
    assert m.ran_env == [{'NOTIFYD_EVENT': 'receive'},
                         {'NOTIFYD_EVENT': 'action', 'NOTIFYD_ACTION': 'reply'},
                         {'NOTIFYD_EVENT': 'close', 'NOTIFYD_CLOSE_REASON': 'dismissed'}]
    m.ran.clear(), m.ran_env.clear()
    other = m.notify('plain', summary='x', timeout=1000)
    scheduler.advance(1000)                                             # expires: no close hook by default
    assert other not in m.active
    assert m.ran == [('run', 'once', other)] and m.ran_env == [{'NOTIFYD_EVENT': 'receive'}]


def test_a_replaced_notification_runs_no_close_hook(make_manager):
    m, *_ = make_manager('rules:\n  - match: {app: vol}\n    run: hook\n    run-on: [close]\n')
    nid = m.notify('vol', summary='50%', hints={'x-dunst-stack-tag': 'v'})
    m.notify('vol', summary='60%', hints={'x-dunst-stack-tag': 'v'})   # replaces it in place
    assert m.ran == []
    m.close(nid)
    assert m.ran_env == [{'NOTIFYD_EVENT': 'close', 'NOTIFYD_CLOSE_REASON': 'closed'}]


def test_click_exec_runs_a_command_and_dismisses(make_manager):
    m, _s, _r, _e, closed, _a = make_manager("click: {middle: 'exec: copy-it --now'}\n")
    nid = m.notify('a', summary='code 123456')
    m.click(nid, 'middle')
    assert m.ran == [('click', 'copy-it --now', nid)]
    assert m.ran_env == [{'NOTIFYD_EVENT': 'click', 'NOTIFYD_BUTTON': 'middle'}]
    assert closed == [(nid, DISMISSED)]


class PendingFilters:
    """A filter runner whose commands answer when the test says: answer(i, result, error)."""

    def __init__(self):
        self.calls = []                       # (command, notification id, timeout, done)

    def __call__(self, command, n, timeout_ms, done):
        self.calls.append((command, n.id, timeout_ms, done))

    def answer(self, index, result=None, error=None):
        self.calls[index][3](result if result is not None or error else {}, error)


FILTERED = ('rules:\n'
            '  - match: {app: chat}\n'
            '    filter: rewrite-it\n'
            '    filter-timeout: 2s\n'
            '    run: hook\n')


def test_a_filter_holds_a_notification_until_it_answers(make_manager):
    filters = PendingFilters()
    m, _s, _r, _e, closed, _a = make_manager(FILTERED, filter_runner=filters)
    nid = m.notify('chat', summary='hi', body='raw')
    assert filters.calls[0][:3] == ('rewrite-it', nid, 2000)
    assert nid not in m.active and m.ran == []                       # not shown, run: not yet
    filters.answer(0, {'summary': ' Hello ', 'body': 'clean', 'urgency': 'critical', 'progress': 40,
                       'icon': 'mail-unread', 'hints': {'x-extra': 1}})
    n = m.active[nid]
    assert (n.summary, n.body, n.urgency, n.progress, n.app_icon) == ('Hello', 'clean', 2, 40, 'mail-unread')
    assert n.hints['x-extra'] == 1 and nid in m.displayed
    assert m.ran == [('run', 'hook', nid)]                            # run: sees the filtered one
    assert closed == []


def test_what_a_filter_prints_counts_for_replacing(make_manager):
    answers = {}

    def runner(_command, n, _timeout, done):
        answers[n.id] = done
    m, _s, _r, events, closed, _a = make_manager('max-visible: 2\nrules: [{match: {app: raw}, filter: x}]',
                                                 filter_runner=runner)

    def send(title, **result):
        nid = m.notify('raw', summary=title)
        answers.pop(nid)(result, None)
        return nid
    first = send('a', hints={'x-dunst-stack-tag': 't'})
    top = m.notify('other', summary='top')
    waits = m.notify('other', summary='waits')
    second = send('b', hints={'x-dunst-stack-tag': 't'})
    assert m.displayed == [top, second] and m.waiting == [waits]        # in its place, not a free one
    assert closed == [(first, CLOSED)] and len(m.history) == 0          # as replaced: not in the history
    m.close(top)
    m.close(waits)
    same = send('c', summary='same')
    again = send('d', summary='same')
    assert same not in m.active and m.active[again].duplicates == 2     # counted as a repeat
    m.hide(second)
    third = send('e', hints={'x-dunst-stack-tag': 't'})
    assert m.hidden == [third] and second not in m.active               # an update stays hidden
    m.snooze(third, 60)
    until = m.snoozed[third][1]
    fourth = send('f', hints={'x-dunst-stack-tag': 't'})
    assert list(m.snoozed) == [fourth] and m.snoozed[fourth][1] == until
    loud = send('g', hints={'x-dunst-stack-tag': 't'}, urgency='critical')
    assert loud in m.displayed and m.snoozed == {}                      # unless it turned critical
    assert send('h', hints={'x-dunst-stack-tag': 't'}, skip=True) not in m.active and loud not in m.active
    assert 'replaced by' in str([e.get('reason') for e in events])


def test_replacing_by_id_closes_another_with_the_same_tag(make_manager):
    m, _s, _r, _e, closed, _a = make_manager('max-visible: 2')
    tag = {'x-dunst-stack-tag': 't'}
    first = m.notify('a', summary='1')
    second = m.notify('a', summary='2', hints=tag)
    waits = m.notify('b', summary='waits', hints=tag)                   # the same tag, another app
    assert m.notify('a', replaces_id=first, summary='3', hints=tag) == first
    assert closed == [(second, CLOSED)] and m.displayed == [waits, first]
    assert m.notify('a', summary='4', hints=tag) == first and len(m.active) == 2
    skipped = m.notify('a', replaces_id=first, summary='5', hints=tag, extra={'skip': True})
    assert skipped == first and list(m.active) == [waits]


def test_replacing_by_id_closes_one_with_the_same_tag_in_its_filter(make_manager):
    pending = []
    m, _s, _r, _e, closed, _a = make_manager('rules: [{match: {summary: slow}, filter: x}]',
                                             filter_runner=lambda _c, _n, _t, done: pending.append(done))
    first = m.notify('a', summary='1')
    slow = m.notify('a', summary='slow', hints={'x-dunst-stack-tag': 't'})
    m.notify('a', replaces_id=first, summary='2', hints={'x-dunst-stack-tag': 't'})
    pending[0]({}, None)
    assert closed == [(slow, CLOSED)] and list(m.active) == [first]


def test_one_shown_again_keeps_its_progress_and_look(make_manager, tmp_path):
    from notifyd.history import History
    m, *_ = make_manager('rules: [{match: {app: a}, buttons: [{label: Next, run: next}]}]')
    m.history = History(10, tmp_path / 'history.jsonl')
    look = {'value': 40, 'x-notifyd-width': 222, 'x-notifyd-position': 'center', 'x-notifyd-hide-parts': 'time',
            'x-notifyd-wrap': 'auto', 'x-notifyd-click-hide': True, 'bgcolor': '#123456', 'hlcolor': ['#f00', '#0f0']}
    nid = m.notify('a', summary='s', actions=['yes', 'Yes'],
                   hints={**look, 'image-data': (1, 1, 3, False, 8, 3, b'abc'), 'x-other': 'x', 'frcolor': 'x' * 500})
    before = m.active[nid]
    m.close(nid)
    m.history = History(10, tmp_path / 'history.jsonl')                 # as after a restart
    entry = m.history[-1]
    assert entry['hints'] == look
    card = m.entry_notification(entry)
    again = m.active[m.pop(nid)]
    for n in (card, again):
        assert n.progress == 40 and n.settings['width'] == 222 and n.settings['position']['anchor'] == 'center'
        for key in ('style', 'hide', 'click', 'image'):
            assert n.settings[key] == before.settings[key], key
    assert [label for _key, label in again.actions] == ['Next']         # the rule's command, not the sender's
    broken = {**entry, 'hints': {'value': {}, 'x-notifyd-width': [1], 'urgency': 2, 'bgcolor': None}}
    assert m.entry_hints(broken) == {'urgency': 1}


def test_a_filter_can_skip_and_bad_output_shows_it_unchanged(make_manager):
    filters = PendingFilters()
    m, _s, _r, events, _c, _a = make_manager(FILTERED, filter_runner=filters)
    skipped = m.notify('chat', summary='spam')
    filters.answer(0, {'skip': True})
    assert skipped not in m.active and kinds(events)[-1] == 'suppressed'
    failed = m.notify('chat', summary='as sent')
    filters.answer(1, error='no answer in 2000 ms')
    assert m.active[failed].summary == 'as sent'
    odd = m.notify('chat', summary='odd')
    filters.answer(2, {'summary': 5, 'colour': 'red'})
    assert m.active[odd].summary == 'odd'
    warnings = [e['message'] for e in events if e['event'] == 'warn']
    assert any('no answer in 2000 ms; shown unchanged' in w for w in warnings)
    assert any('summary: expected text' in w for w in warnings) and any('colour: not a field' in w for w in warnings)


def test_a_filter_progress_that_is_not_finite_is_refused_and_it_still_shows(make_manager):
    # json.loads accepts NaN, Infinity and 1e400; int() on them raised and lost the notification
    filters = PendingFilters()
    m, _s, _r, events, closed, _a = make_manager(FILTERED, filter_runner=filters)
    for index, value in enumerate((float('nan'), float('inf'), -float('inf'))):
        nid = m.notify('chat', summary=f'n{index}', hints={'value': 10})
        filters.answer(index, {'progress': value})
        assert m.active[nid].progress == 10, value                    # shown, its own value kept
    over = m.notify('chat', summary='over')
    filters.answer(3, {'progress': 250.7})
    assert m.active[over].progress == 100                             # clamped to 0-100
    warnings = [e['message'] for e in events if e['event'] == 'warn']
    assert sum('progress: expected a number 0-100' in w for w in warnings) == 3
    assert closed == []


def test_a_filter_result_that_breaks_apply_filter_still_admits_it(make_manager, monkeypatch):
    import notifyd.manager as manager_module

    def broken(_n, _result):
        raise ValueError('boom')
    monkeypatch.setattr(manager_module, 'apply_filter', broken)
    filters = PendingFilters()
    m, _s, _r, events, _c, _a = make_manager(FILTERED, filter_runner=filters)
    nid = m.notify('chat', summary='kept')
    filters.answer(0, {'summary': 'x'})
    assert m.active[nid].summary == 'kept'
    assert any('boom; shown as far as it applied' in e['message'] for e in events if e['event'] == 'warn')


def test_a_replaced_or_closed_notification_ignores_its_late_filter(make_manager):
    filters = PendingFilters()
    m, _s, _r, _e, closed, _a = make_manager(FILTERED, filter_runner=filters)
    first = m.notify('chat', summary='one')
    second = m.notify('chat', summary='two', replaces_id=first)      # same id, its own filter
    assert second == first and len(filters.calls) == 2
    filters.answer(0, {'summary': 'stale'})                           # the older one's answer: dropped
    assert first not in m.active
    filters.answer(1, {})
    assert m.active[first].summary == 'two'
    gone = m.notify('chat', summary='closed early')
    assert m.close(gone) is True and closed == [(gone, CLOSED)]       # NotificationClosed, never shown
    filters.answer(2, {'summary': 'late'})
    assert gone not in m.active


def test_a_notification_in_its_filter_is_listed(make_manager):
    # notifyd-send --listen ID right after sending looks it up in List: one in its filter is open too
    filters = PendingFilters()
    m, *_ = make_manager(FILTERED, filter_runner=filters)
    nid = m.notify('chat', summary='new')
    assert [(e['id'], e['state']) for e in m.listing()] == [(nid, 'filtering')]
    filters.answer(0, {})
    assert [(e['id'], e['state']) for e in m.listing()] == [(nid, 'shown')]
    m.notify('chat', summary='update', replaces_id=nid)                # an update in its filter: listed once
    assert [(e['id'], e['state'], e['summary']) for e in m.listing()] == [(nid, 'shown', 'new')]


def test_no_filter_runner_shows_it_unfiltered(make_manager):
    m, *_ = make_manager(FILTERED)
    nid = m.notify('chat', summary='direct')
    assert m.active[nid].summary == 'direct'


def test_a_timed_pause_resumes_on_its_own(make_manager):
    m, scheduler, *_ = make_manager()
    m.pause(True, 3600)
    nid = m.notify('a', summary='held')
    assert m.paused and nid in m.held_back and m.status()['paused_until'] > 0
    scheduler.advance(3599 * 1000)
    assert m.paused
    scheduler.advance(2000)
    assert not m.paused and nid in m.displayed and m.status()['paused_until'] is None
    m.pause(True, 60)
    m.pause(True)                                                     # a plain pause replaces the timed one
    scheduler.advance(120 * 1000)
    assert m.paused and m.pause_until is None


def test_a_timed_pause_and_mode_outlive_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.pause(True, 600)
    m.set_mode('focus', 600)
    again, scheduler, *_ = make_manager(state_path=state)
    assert again.paused and again.mode == 'focus' and again.pause_until and again.mode_until
    scheduler.advance(601 * 1000)
    assert not again.paused and again.mode == 'normal'
    saved = json.loads(state.read_text())
    saved.update({'paused': True, 'paused_until': 1.0, 'mode': 'focus', 'mode_until': 1.0, 'mode_after': 'quiet'})
    state.write_text(json.dumps(saved))                               # both ended while notifyd was down
    late, *_ = make_manager(state_path=state)
    assert not late.paused and late.mode == 'quiet'


def test_a_timed_mode_goes_back_to_the_mode_before_it(make_manager):
    m, scheduler, *_ = make_manager()
    m.set_mode('work')
    m.set_mode('focus', 60)
    m.set_mode('meeting', 30)                                         # another timed one: back to work after
    scheduler.advance(31 * 1000)
    assert m.mode == 'work' and m.mode_until is None
    scheduler.advance(60 * 1000)
    assert m.mode == 'work'                                           # the first timer was replaced
    m.set_mode('focus', 60)
    m.set_mode('other')                                               # a plain switch ends the timed one
    scheduler.advance(61 * 1000)
    assert m.mode == 'other'


def test_missed_counts_what_expired_unclicked_until_the_center_opens(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, scheduler, *_ = make_manager(state_path=state)
    m.notify('a', summary='one', timeout=1000)
    m.notify('a', summary='two', timeout=1000)
    clicked = m.notify('a', summary='three', timeout=5000)
    m.click(clicked, 'left')                                          # dismissed: seen, not missed
    scheduler.advance(1000)
    assert m.missed == 2 and m.status()['missed'] == 2
    assert make_manager(state_path=state)[0].missed == 2              # kept over a restart
    m.seen()
    assert m.missed == 0
    skipped, *_ = make_manager('rules:\n  - match: {app: noise}\n    skip: true\n')
    skipped.notify('noise', summary='x')
    assert skipped.missed == 0                                        # a skipped one was never meant to show


def test_close_by_criteria(make_manager):
    m, _s, _r, _e, closed, _a = make_manager()
    a = m.notify('Slack', summary='hi', hints={'urgency': 0})
    m.notify('Slack', summary='Build failed')
    c = m.notify('Signal', summary='hi')
    m.pause(True)
    held = m.notify('Slack', summary='later')
    assert m.close_matching({'app': 'Slack', 'urgency': 'low'}) == 1 and closed == [(a, CLOSED)]
    assert m.close_matching({'summary': '/^(build|later)/i'}) == 2
    assert set(m.active) == {c} and held not in m.held_back
    with pytest.raises(ValueError, match='unknown field'):
        m.close_matching({'colour': 'red'})
    with pytest.raises(ValueError, match='at least one'):
        m.close_matching({})
    with pytest.raises(ValueError, match='bad regex'):
        m.close_matching({'app': '/[/'})


def test_a_rule_position_makes_its_own_stack_with_its_own_room(make_manager):
    m, *_ = make_manager('max-visible: 2\n'
                         'rules:\n'
                         '  - match: {app: Volume}\n'
                         '    position: {anchor: bottom-center, margin: 80}\n')
    chat = [m.notify('chat', summary=f'c{i}', timeout=0) for i in range(3)]
    assert m.waiting == [chat[2]]                                    # the main stack is full
    volume = m.notify('Volume', summary='50%', timeout=0)
    assert volume in m.displayed                                     # its stack has room of its own
    assert m.active[volume].stack != m.active[chat[0]].stack
    second = m.notify('Volume', summary='other', timeout=0)
    third = m.notify('Volume', summary='third', timeout=0)
    assert m.waiting == [chat[2], third]
    m.close(second)                                                  # room in the volume stack only
    assert m.waiting == [chat[2]] and third in m.displayed
    m.close(chat[0])
    assert m.waiting == [] and chat[2] in m.displayed


def test_rule_positions_are_checked():
    for bad in ("position: {anchor: middle}", "position: {follow: keyboard}"):
        with pytest.raises(ConfigError):
            load_config(text=f'rules:\n  - match: {{app: x}}\n    {bad}\n')
    assert load_config(text='rules:\n  - match: {app: x}\n    position: {anchor: top-left}\n').rules


def test_inline_reply(make_manager):
    m, *_ = make_manager('rules:\n  - match: {app: chat}\n    run: hook\n    run-on: [action]\n')
    replies = []
    m.on_reply = lambda nid, text: replies.append((nid, text))
    nid = m.notify('chat', summary='Ann: lunch?', actions=['inline-reply', 'Reply', 'default', 'Open'])
    assert m.reply(nid, '   ') is False and nid in m.active                # nothing typed
    assert m.reply(nid, 'sure, 12:30') is True
    assert replies == [(nid, 'sure, 12:30')] and nid not in m.active
    assert m.ran_env == [{'NOTIFYD_EVENT': 'action', 'NOTIFYD_ACTION': 'inline-reply',
                          'NOTIFYD_REPLY': 'sure, 12:30'}]
    plain = m.notify('chat', summary='no reply here', actions=['default', 'Open'])
    assert m.reply(plain, 'x') is False
    asks = m.notify('chat', summary='ask', actions=['inline-reply', 'Reply'])
    assert m.invoke(asks, 'inline-reply') is False and asks in m.active    # no renderer to ask for text


class Clipboard:
    def __init__(self):
        self.copied = []

    def copy_text(self, text, clear_ms=0):
        self.copied.append((text, clear_ms))


def test_a_one_time_code_gets_a_copy_button(make_manager):
    m, _s, renderer, _e, closed, actions = make_manager('rules:\n  - match: {app: bank}\n    copy-code: false\n')
    clipboard = Clipboard()
    renderer.copy_text = clipboard.copy_text
    nid = m.notify('Signal', summary='Ann', body='<b>Your login code is 734 912</b>', actions=['default', 'Open'])
    assert m.active[nid].actions[-1] == ('notifyd-copy-code', 'Copy 734912')
    assert m.invoke(nid, 'notifyd-copy-code') is True
    assert clipboard.copied == [('734912', 60000)] and actions == []  # the sender hears nothing
    assert closed == [(nid, DISMISSED)]
    plain = m.notify('chat', summary='lunch at 1230?')
    assert m.active[plain].actions == []
    off = m.notify('bank', summary='Your code is 445566')
    assert m.active[off].actions == []                                                    # copy-code: false


def test_a_timed_pause_that_ran_out_waits_for_the_daemon_to_be_wired(tmp_path):
    import io

    from fakes import FakeScheduler, RecordingRenderer
    from notifyd.log import EventLog
    from notifyd.manager import Manager
    state = tmp_path / 'state.json'
    held = {'app': 'a', 'summary': 'held', 'body': '', 'app_icon': '', 'actions': [], 'hints': {},
            'timeout': -1, 'sender': {}, 'received': 1.0}
    state.write_text(json.dumps({'mode': 'normal', 'paused': True, 'held': [held], 'paused_until': 1.0}))
    m = Manager(load_config(text=''), EventLog(stream=io.StringIO(), color='never'), FakeScheduler(),
                state_path=state)
    assert m.paused and m.displayed == []                        # nothing shows before it is wired
    renderer, closed = RecordingRenderer(), []
    m.renderer, m.on_closed = renderer, lambda nid, reason: closed.append((nid, reason))
    m.start()
    assert not m.paused and len(m.displayed) == 1
    assert [call[0] for call in renderer.calls] == ['show']       # drawn by the real renderer


def test_a_replacement_in_its_filter_survives_the_old_one_closing(make_manager):
    filters = PendingFilters()
    m, scheduler, _r, _e, closed, _a = make_manager('rules:\n  - match: {summary: /update/}\n'
                                                    '    filter: tidy\n', filter_runner=filters)
    first = m.notify('app', summary='progress 10', timeout=1000)
    update = m.notify('app', summary='update 20', replaces_id=first)
    assert update == first and first in m.filtering
    scheduler.advance(1000)                                          # the old one expires meanwhile
    assert closed == [(first, EXPIRED)] and first in m.filtering
    filters.answer(0, {})
    assert m.active[first].summary == 'update 20' and first in m.displayed   # shown as a new one


def test_filtering_ones_count_for_replace_close_all_and_close_by_fields(make_manager):
    filters = PendingFilters()
    m, _s, _r, _e, closed, _a = make_manager(FILTERED, filter_runner=filters)
    a = m.notify('chat', summary='vol 10', hints={'x-dunst-stack-tag': 'vol'})
    b = m.notify('chat', summary='vol 20', hints={'x-dunst-stack-tag': 'vol'})   # replaces the pending one
    assert b == a and len(m.filtering) == 1
    filters.answer(0, {})                                             # the superseded answer: dropped
    filters.answer(1, {})
    assert [n.summary for n in m.active.values()] == ['vol 20']
    pending = m.notify('chat', summary='still filtering')
    assert m.close_matching({'summary': '/filtering/'}) == 1 and closed[-1] == (pending, CLOSED)
    shown = m.notify('chat', summary='shown')
    filters.answer(3, {})
    m.notify('chat', summary='its update', replaces_id=shown)        # pending, replacing an open one
    m.notify('chat', summary='not open yet')
    assert m.close_all() == 3                                        # vol 20, shown (its update goes too), not open yet
    filters.answer(4, {}), filters.answer(5, {})
    assert m.active == {} and m.filtering == {}                      # the update did not come back


def test_a_reload_moves_open_notifications_to_the_new_position(make_manager):
    m, *_ = make_manager('max-visible: 1\n')
    first = m.notify('a', summary='one', timeout=0)
    waits = m.notify('a', summary='two', timeout=0)
    old_stack = m.active[first].stack
    m.reload(load_config(text='max-visible: 2\nposition: {anchor: bottom-left}\n'))
    assert m.active[first].settings['position']['anchor'] == 'bottom-left'
    assert m.active[first].stack != old_stack and m.active[first].stack == m.active[waits].stack
    assert m.displayed == [waits, first] and m.waiting == []          # the new room is used at once


def test_a_replace_that_moves_to_another_stack_refills_the_old_one(make_manager):
    m, *_ = make_manager('max-visible: 1\nrules:\n  - match: {summary: /^vol/}\n'
                         '    position: {anchor: bottom-center}\n')
    first = m.notify('a', summary='one', timeout=0, hints={'x-dunst-stack-tag': 't'})
    waits = m.notify('a', summary='two', timeout=0)
    assert m.waiting == [waits]
    m.notify('a', summary='vol 50', timeout=0, hints={'x-dunst-stack-tag': 't'})   # replaces it, other stack
    assert m.waiting == [] and set(m.displayed) == {first, waits}


def test_a_timed_pause_or_mode_is_at_most_30_days(make_manager):
    m, *_ = make_manager()
    with pytest.raises(ValueError, match='30 days'):
        m.pause(True, 31 * 86400)
    with pytest.raises(ValueError, match='30 days'):
        m.set_mode('focus', 31 * 86400)
    assert not m.paused and m.pause_until is None and m.mode == 'normal' and m.mode_until is None
    m.pause(True, 30 * 86400)
    assert m.paused and m.pause_until


def test_the_default_action_of_the_newest_on_screen(make_manager):
    m, _s, _r, _e, _c, actions = make_manager('rules:\n  - match: {app: player}\n'
                                              '    buttons: [{label: Next, run: "true"}]\n')
    assert m.default_target() is None and m.invoke_default() == 0
    claude = m.notify('Claude Code', summary='waiting', actions=['default', 'Open'], timeout=0)
    m.notify('chat', summary='two choices', actions=['yes', 'Yes', 'no', 'No'], timeout=0)   # none is default
    m.notify('player', summary='song', timeout=0)                     # only a rule's own button
    m.notify('Google', summary='Your code is 123456', timeout=0)      # only Copy
    assert m.default_target() == (claude, 'default')                  # the newest that has one
    single = m.notify('backup', summary='done', actions=['show', 'Show log'], timeout=0)
    assert m.default_target() == (single, 'show')                     # a single action counts
    assert m.invoke_default() == single and actions == [(single, 'show')]
    assert m.invoke_default() == claude and actions[-1] == (claude, 'default')   # then the next one
    m.pause(True)
    held = m.notify('Claude Code', summary='held back', actions=['default', 'Open'])
    assert m.default_target() is None and held in m.held_back        # only what is on screen


def test_the_senders_close_takes_its_filtered_update_too(make_manager):
    filters = PendingFilters()
    m, _s, _r, _e, closed, _a = make_manager('rules:\n  - match: {summary: /update/}\n    filter: tidy\n',
                                             filter_runner=filters)
    nid = m.notify('app', summary='progress 10', timeout=0)
    m.notify('app', summary='update 20', replaces_id=nid)
    m.sender_close(nid)
    filters.answer(0, {})
    assert closed == [(nid, CLOSED)] and nid not in m.active          # gone, as the app expects


def test_shutdown_signals_each_held_one_once(make_manager):
    filters = PendingFilters()
    m, _s, _r, _e, closed, _a = make_manager('rules:\n  - match: {summary: /update/}\n    filter: tidy\n',
                                             filter_runner=filters)
    m.pause(True)
    held = m.notify('app', summary='held')
    m.notify('app', summary='update', replaces_id=held)
    pending = m.notify('app', summary='update alone')               # not open yet: closed once by close_all
    m.shutdown()
    assert sorted(closed) == sorted([(held, UNDEFINED), (pending, CLOSED)])


def test_a_timer_too_far_ahead_in_the_state_ends_at_start(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    state.write_text(json.dumps({'mode': 'focus', 'paused': True, 'held': [], 'paused_until': 9e12,
                                 'mode_until': 9e12, 'mode_after': 'normal'}))
    m, _s, _r, events, *_ = make_manager(state_path=state)          # make_manager calls start()
    assert not m.paused and m.mode == 'normal'
    assert sum('too far ahead' in e.get('message', '') for e in events) == 2


def test_a_damaged_history_file_keeps_what_it_can(tmp_path):
    import io

    from notifyd.history import History
    from notifyd.log import EventLog
    path = tmp_path / 'history.jsonl'
    good = {'id': 3, 'app': 'a', 'summary': 'kept', 'urgency': 'normal'}
    path.write_bytes(b'\n'.join([json.dumps(good).encode(), b'[1, 2]', b'{"app": "no id"}',
                                 b'{"id": 4, "urgency": "urgent"}', b'{"id": 5, "summary": "caf\xe9"}',
                                 b'{"id": 6, "summary": 7}', b'cut sho']) + b'\n')
    stream = io.StringIO()
    history = History(10, path, EventLog(stream=stream, color='never'))
    assert [e['id'] for e in history.entries] == [3, 5]               # a bad byte is replaced, not fatal
    assert '5 damaged line(s) left out' in stream.getvalue()
    assert history.remove(3) == 1                                     # and the rest works


def test_the_default_action_skips_empty_keys_and_goes_by_arrival(make_manager):
    m, *_ = make_manager('max-visible: 1')
    empty = m.notify('a', summary='empty key', actions=['', 'Nothing'], timeout=0)
    assert m.default_target() is None                                # an empty key is no action
    m.close(empty)
    first = m.notify('a', summary='first', timeout=0)
    waited = m.notify('a', summary='waited', actions=['default', 'Open'], timeout=0)   # arrives 2nd, waits
    later = m.notify('a', summary='later', actions=['default', 'Open'], timeout=0)     # arrives 3rd, waits
    for nid, when in ((first, 100.0), (waited, 200.0), (later, 300.0)):
        m.active[nid].received = when
    m.config.settings['max-visible'] = 2
    m._fill_waiting()                                                # 'waited' shows, then 'later'... in order
    m.close(first)
    assert set(m.displayed) == {waited, later}
    m.displayed.reverse()                                            # 'waited' shown last, say after a reload
    assert m.default_target() == (later, 'default')                  # still the latest arrival
    reply = m.notify('chat', summary='Ann', actions=['inline-reply', 'Reply'], timeout=0)
    m.active[reply].received = 400.0
    m.config.settings['max-visible'] = 3
    m._fill_waiting()
    assert m.default_target() == (reply, 'inline-reply')             # a lone reply opens the reply field


def test_a_stack_over_max_visible_after_a_change_queues_its_newest(make_manager):
    m, _s, renderer, *_ = make_manager('max-visible: 1\nrules:\n  - match: {summary: /^vol/}\n'
                                       '    position: {anchor: bottom-center}\n')
    volume = m.notify('a', summary='vol 10', timeout=0)
    chat = m.notify('a', summary='chat', timeout=0, hints={'x-dunst-stack-tag': 't'})
    assert set(m.displayed) == {volume, chat}                       # one per stack
    m.notify('a', summary='vol 20', timeout=0, hints={'x-dunst-stack-tag': 't'})   # chat moves to the volume stack
    assert m.displayed == [volume] and m.waiting == [chat]           # the newer one waits for room
    assert ('close', chat) in renderer.calls
    m.close(volume)
    assert m.displayed == [chat] and m.waiting == []


def test_a_preset_switch_restyles_what_is_open(make_manager):
    m, *_ = make_manager('preset: deadd\nrules:\n  - match: {app: own}\n    preset: nord\n')
    nid = m.notify('a', summary='open')
    own = m.notify('own', summary='its rule picks nord')
    m.config.settings['preset'] = 'dracula'                          # what Daemon.set_preset does
    m.restyle()
    assert m.active[nid].settings['preset'] == 'dracula'
    assert m.active[own].settings['preset'] == 'nord'                 # a rule's preset still wins


KEEP = {'x-notifyd-keep-actions': True}


def test_a_replace_with_the_keep_actions_hint_keeps_the_senders_actions(make_manager):
    m, _s, _r, _e, _c, invoked = make_manager(
        'rules:\n  - match: {app: job}\n    buttons: [{label: Log, run: "true"}]\n')
    nid = m.notify('job', summary='0%', actions=['stop', 'Stop', 'default', ''], hints={'action-icons': True})
    again = m.notify('job', replaces_id=nid, summary='40%', hints={**KEEP, 'value': 40})
    n = m.active[again]
    assert again == nid and n.summary == '40%'
    assert n.actions == [('stop', 'Stop'), ('default', ''), ('notifyd-button-0', 'Log')]   # the rule's once
    assert n.action_icons                                    # it draws them as before
    # a chain of updates keeps them; one that sends its own actions has those instead
    m.notify('job', replaces_id=nid, summary='60%', hints=KEEP)
    assert [k for k, _ in m.active[nid].actions] == ['stop', 'default', 'notifyd-button-0']
    m.invoke(nid, 'stop')                                    # a kept action signals as the sent one did
    assert invoked == [(nid, 'stop')]
    nid = m.notify('job', summary='0%', actions=['stop', 'Stop'])
    m.notify('job', replaces_id=nid, summary='done', actions=['open', 'Open'], hints=KEEP)
    assert [k for k, _ in m.active[nid].actions] == ['open', 'notifyd-button-0']


def test_keep_actions_needs_the_hint_and_something_to_replace(make_manager):
    m, *_ = make_manager()
    nid = m.notify('job', summary='0%', actions=['stop', 'Stop'])
    m.notify('job', replaces_id=nid, summary='40%')
    assert m.active[nid].actions == []                       # the spec's replace: without the hint they go
    m.close(nid)
    again = m.notify('job', replaces_id=nid, summary='late', hints=KEEP)
    assert m.active[again].actions == []                     # nothing open to keep them from
    tagged = m.notify('job', summary='a', actions=['stop', 'Stop'], hints={'x-dunst-stack-tag': 't'})
    m.notify('job', summary='b', hints={**KEEP, 'x-dunst-stack-tag': 't'})
    assert m.active[tagged].actions == [('stop', 'Stop')]    # a replace by tag keeps them too


def test_kept_actions_go_through_the_new_rules_drops(make_manager):
    m, *_ = make_manager('rules:\n  - match: {summary: done}\n    actions: {drop: [stop]}\n')
    nid = m.notify('job', summary='running', actions=['stop', 'Stop', 'log', 'Log'])
    m.notify('job', replaces_id=nid, summary='done', hints=KEEP)
    assert m.active[nid].actions == [('log', 'Log')]


RULES = ('rules:\n'
         '  - name: quiet\n'
         '    match: {app: chat}\n'
         '    timeout: 1s\n'
         '  - name: loud\n'
         '    enabled: false\n'
         '    match: {app: chat}\n'
         '    urgency: critical\n'
         '  - match: {app: mail}\n'
         '    timeout: 2s\n')


def test_rules_turn_on_and_off_by_name(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, _s, _r, events, _c, _a = make_manager(RULES, state_path=state)
    assert m.rule_listing() == [{'name': 'quiet', 'on': True, 'default': True},
                                {'name': 'loud', 'on': False, 'default': False},
                                {'name': 'mail', 'on': True, 'default': True}]     # unnamed: its app
    first = m.notify('chat', summary='one')
    assert m.active[first].rules == ['quiet'] and m.active[first].timeout == 1000
    assert m.set_rule('quiet', 'off') is False
    assert m.active[first].rules == [] and m.active[first].timeout == 1000   # its look follows; its timer stays
    assert m.status()['rules_off'] == ['quiet', 'loud']
    assert m.set_rule('loud', 'toggle') is True
    second = m.notify('chat', summary='two')
    assert m.active[second].rules == ['loud'] and m.active[second].urgency == 2
    assert json.loads(state.read_text())['rules'] == {'quiet': False, 'loud': True}
    assert [e['message'] for e in events if e['event'] == 'rule'] == ['quiet off', 'loud on']
    assert m.set_rule('nope', 'on') is None
    assert m.set_rule('quiet', 'on') is True
    assert json.loads(state.read_text())['rules'] == {'loud': True}                  # back to the config's

    again, *_ = make_manager(RULES, state_path=state)                                 # kept across a restart
    assert [e['on'] for e in again.rule_listing()] == [True, True, True]


def test_rule_overrides_of_rules_gone_from_the_config_are_dropped(make_manager, tmp_path):
    from notifyd.config import load_config
    state = tmp_path / 'state.json'
    m, *_ = make_manager(RULES, state_path=state)
    m.set_rule('quiet', 'off')
    m.set_rule('mail', 'off')
    m.reload(load_config(text='rules:\n  - name: quiet\n    match: {app: chat}\n'))
    assert m.rule_overrides == {'quiet': False}
    assert json.loads(state.read_text())['rules'] == {'quiet': False}


SCHEDULE = ("schedule:\n"
            "  - { pause: true, from: '22:00', to: '07:00', days: weekdays }\n"
            "  - { mode: focus, from: '09:00', to: '12:00', days: [mon] }\n")


def scheduled(make_manager, monkeypatch, start, text=SCHEDULE, **kwargs):
    """make_manager(TEXT) on a wall clock (time.time()) at START, a local datetime, that moves with the
    fake scheduler; set before the manager starts, since start() opens the windows open now."""
    import datetime as dt
    box = {}
    monkeypatch.setattr('notifyd.manager.time.time',
                        lambda: start.timestamp() + (box['s'].time / 1000 if 's' in box else 0))
    made = make_manager(text, **kwargs)
    box['s'] = made[1]
    return (*made, lambda: dt.datetime.fromtimestamp(start.timestamp() + box['s'].time / 1000))


def test_a_schedule_window_starts_a_pause_that_ends_with_it(make_manager, monkeypatch, tmp_path):
    import datetime as dt
    state = tmp_path / 'state.json'
    m, s, _r, events, _c, _a, now = scheduled(make_manager, monkeypatch, dt.datetime(2026, 12, 7, 21, 58),
                                              state_path=state)                  # a Monday
    assert not m.paused
    s.advance(3 * 60 * 1000)                                                      # 22:01
    assert m.paused and m.pause_until == dt.datetime(2026, 12, 8, 7, 0).timestamp()
    assert any('do not disturb until 07:00' in e.get('message', '') for e in events)
    m.pause(False)                                                                # by hand: it wins
    s.advance(30 * 60 * 1000)
    assert not m.paused
    s.advance(9 * 3600 * 1000)                                                    # Tuesday 07:31
    assert not m.paused and now().hour == 7
    s.advance(int(14.5 * 3600 * 1000))                                            # Tuesday 22:01
    assert m.paused
    s.advance(9 * 3600 * 1000)                                                    # Wednesday 07:01
    assert not m.paused                                                           # the timed pause ended
    assert json.loads(state.read_text())['schedule'] == {
        'pause 22:00-07:00 mon,tue,wed,thu,fri': dt.datetime(2026, 12, 8, 22, 0).timestamp()}


def test_a_window_open_at_start_acts_once_also_across_a_restart(make_manager, monkeypatch, tmp_path):
    import datetime as dt
    state = tmp_path / 'state.json'
    m, *_ = scheduled(make_manager, monkeypatch, dt.datetime(2026, 12, 7, 10, 0), state_path=state)   # focus
    assert m.mode == 'focus' and m.mode_until == dt.datetime(2026, 12, 7, 12, 0).timestamp()
    m.set_mode('normal')                                                          # by hand
    again, *_ = scheduled(make_manager, monkeypatch, dt.datetime(2026, 12, 7, 10, 30), state_path=state)
    assert again.mode == 'normal'                                                 # this opening already acted


def test_a_window_leaves_an_open_ended_pause_and_extends_a_shorter_one(make_manager, monkeypatch):
    import datetime as dt
    m, s, *_ = scheduled(make_manager, monkeypatch, dt.datetime(2026, 12, 7, 21, 0))
    m.pause(True)                                                                 # no end
    s.advance(61 * 60 * 1000)                                                     # 22:01
    assert m.paused and m.pause_until is None
    m.pause(False)
    m.pause(True, seconds=30 * 60)                                                # ends 22:31
    m.schedule_opened.clear()
    m._check_schedule()
    assert m.pause_until == dt.datetime(2026, 12, 8, 7, 0).timestamp()            # runs on to 07:00


def test_a_reload_drops_windows_gone_from_the_config(make_manager, monkeypatch, tmp_path):
    import datetime as dt

    from notifyd.config import load_config
    state = tmp_path / 'state.json'
    m, *_ = scheduled(make_manager, monkeypatch, dt.datetime(2026, 12, 7, 23, 0), state_path=state)
    assert m.paused and len(m.schedule_opened) == 1
    m.reload(load_config(text=''))
    assert m.schedule_opened == {} and m.schedule_timer is None
    assert json.loads(state.read_text())['schedule'] == {}


def test_inhibitors_pause_until_the_last_one_ends(make_manager):
    m, *_ = make_manager()
    first = m.inhibit('obs', owner=':1.5')
    nid = m.notify('a', summary='held')
    assert m.paused and nid in m.held_back
    m.inhibit('game', owner=':1.6')
    assert m.status()['inhibited_by'] == ['obs', 'game']
    assert m.uninhibit(first) and m.paused                           # one still holds on
    assert not m.uninhibit(first)                                     # once only
    assert m.uninhibit_owner(':1.6') == 1                             # its client left the bus
    assert not m.paused and nid in m.displayed and m.status()['inhibited_by'] == []


def test_a_pause_by_hand_outlasts_inhibitors_and_a_resume_ends_them(make_manager):
    m, *_ = make_manager()
    m.pause(True)
    cookie = m.inhibit('obs')
    m.uninhibit(cookie)
    assert m.paused                                                   # it was paused before: stays so
    m.pause(False)
    m.inhibit('obs')
    m.pause(True)                                                     # paused by hand meanwhile
    m.uninhibit_owner(None)
    assert m.paused
    m.pause(False)
    m.inhibit('obs')
    m.inhibit('game')
    m.pause(False)                                                    # a plain resume ends them all
    assert not m.paused and m.inhibitors == {}


def test_a_timed_pause_ending_under_an_inhibitor_keeps_holding(make_manager):
    m, scheduler, *_ = make_manager()
    m.pause(True, 60)
    cookie = m.inhibit('obs')
    scheduler.advance(61 * 1000)
    assert m.paused                                                   # the inhibitor holds on
    m.uninhibit(cookie)
    assert not m.paused


def test_an_inhibited_pause_waits_for_its_clients_after_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.inhibit('obs')
    m.notify('a', summary='held')
    assert json.loads(state.read_text())['inhibited'] is True
    m.shutdown()
    again, scheduler, *_ = make_manager(state_path=state)
    assert again.paused and len(again.held_back) == 1
    cookie = again.inhibit('obs')                                     # ctl inhibit registers again
    scheduler.advance(20 * 1000)
    assert again.paused
    again.uninhibit(cookie)
    assert not again.paused and again.displayed
    again.inhibit('obs')
    again.shutdown()
    late, scheduler, *_ = make_manager(state_path=state)
    assert late.paused
    scheduler.advance(10 * 1000)                                      # nobody came back: resume
    assert not late.paused


SNOOZE = 'snooze-default: 5m\nrules:\n- match: {app: mail}\n  snooze-buttons: [10m, 1h]\n'


def test_snooze_hides_and_shows_it_again_as_itself(make_manager):
    m, scheduler, _renderer, _events, closed, actions = make_manager(SNOOZE)
    nid = m.notify('mail', summary='Ann', actions=['open', 'Open'])
    assert m.active[nid].actions == [('open', 'Open'), ('notifyd-snooze-600', 'Snooze 10m'),
                                     ('notifyd-snooze-3600', 'Snooze 1h')]
    assert m.invoke(nid, 'notifyd-snooze-600')                       # the button: no signal, not closed
    assert nid not in m.displayed and nid in m.active and closed == [] and actions == []
    assert [e['state'] for e in m.listing()] == ['snoozed'] and m.status()['snoozed'] == 1
    scheduler.advance(599 * 1000)
    assert nid not in m.displayed
    scheduler.advance(2000)
    assert nid in m.displayed and m.snoozed == {}                    # the same id: its actions still work
    assert m.invoke(nid, 'open') and actions == [(nid, 'open')]


def test_snooze_default_again_replace_and_close(make_manager):
    m, scheduler, *_ = make_manager(SNOOZE)
    nid = m.notify('a', summary='one')
    assert m.snooze(nid) and m.snoozed[nid][1] - time.time() == pytest.approx(300, abs=2)   # snooze-default
    assert m.snooze(nid, 60)                                          # again: its time moves
    m.notify('a', replaces_id=nid, summary='two')                    # an update stays hidden
    assert nid not in m.displayed and m.active[nid].summary == 'two'
    scheduler.advance(61 * 1000)
    assert nid in m.displayed
    other = m.notify('a', summary='three')
    m.snooze(other, 60)
    m.close(other)                                                    # closed while snoozed: never back
    scheduler.advance(61 * 1000)
    assert other not in m.displayed and m.snoozed == {}
    assert not m.snooze(999)
    with pytest.raises(ValueError):
        m.snooze(nid, 31 * 86400)


def test_a_snooze_ending_while_paused_is_held_back(make_manager):
    m, scheduler, *_ = make_manager()
    nid = m.notify('a', summary='one')
    m.snooze(nid, 60)
    m.pause(True)
    scheduler.advance(61 * 1000)
    assert nid in m.held_back
    m.pause(False)
    assert nid in m.displayed


def test_snoozed_ones_outlive_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, _s, _r, _e, closed, _a = make_manager(state_path=state)
    later = m.notify('a', summary='later')
    soon = m.notify('a', summary='soon')
    m.snooze(later, 3600)
    m.snooze(soon, 3600)
    saved = json.loads(state.read_text())
    assert [r['summary'] for r in saved['snoozed']] == ['later', 'soon']
    m.shutdown()
    assert (later, UNDEFINED) in closed and (soon, UNDEFINED) in closed   # their ids end
    saved = json.loads(state.read_text())
    saved['snoozed'][1]['until'] = 1.0                                # its time came while notifyd was down
    state.write_text(json.dumps(saved))
    again, scheduler, *_ = make_manager(state_path=state)
    shown = [again.active[nid].summary for nid in again.displayed]
    assert shown == ['soon'] and len(again.snoozed) == 1
    scheduler.advance(3601 * 1000)
    assert [again.active[nid].summary for nid in again.displayed] == ['later']   # 'soon' timed out meanwhile


def test_rate_limit_folds_a_flood_into_one_counted_card(make_manager):
    m, scheduler, *_ = make_manager('rate-limit: {count: 3, per: 10s}\ntimeout: never\nmax-visible: 20\n')
    ids = [m.notify('spam', summary=f's{i}') for i in range(7)]
    other = m.notify('chat', summary='hi')                            # another app has its own count
    flood = ids[3]
    assert ids[4:] == [flood] * 3                                     # past 3 in 10s: one card counts the rest
    assert m.displayed == [other, flood, ids[2], ids[1], ids[0]]
    assert m.active[flood].duplicates == 4 and m.active[flood].summary == 's6'
    assert [(e['summary'], e['closed']) for e in m.history] == [('s3', 'flood'), ('s4', 'flood'), ('s5', 'flood')]
    scheduler.advance(10_001)                                         # it calmed down: cards again
    progress = m.notify('spam', summary='bar')
    for value in range(5):                                            # updates of one card are not new cards
        m.notify('spam', summary='bar', replaces_id=progress, hints={'value': value})
    late = [m.notify('spam', summary=f'late{i}') for i in range(2)]
    assert flood not in (progress, *late) and len({progress, *late}) == 3
    assert m.active[flood].summary == 's6'


def test_rate_limit_in_a_rule_and_its_checks():
    rule = load_config(text='rules:\n- match: {app: spam}\n  rate-limit: {count: 2, per: 1m}\n').rules[0]
    assert rule.modify['rate-limit'] == {'count': 2, 'per': 60000}
    assert load_config(text='rate-limit: false').settings['rate-limit'] is None
    for bad in ('rate-limit: 5', 'rate-limit: {count: 0, per: 1s}', 'rate-limit: {count: 2}',
                'rate-limit: {count: 2, per: 0}', 'rate-limit: {count: true, per: 1s}'):
        with pytest.raises(ConfigError, match='rate-limit'):
            load_config(text=bad)


def test_timed_pause_mode_and_snooze_end_on_time_after_a_suspend(make_manager, monkeypatch):
    """GLib's timers stand still while the machine sleeps; the wall clock does not."""
    m, scheduler, *_ = make_manager()
    asleep = [0.0]
    real = time.time
    monkeypatch.setattr('notifyd.manager.time.time', lambda: real() + asleep[0] + scheduler.time / 1000)
    nid = m.notify('a', summary='one')
    m.snooze(nid, 3600)
    m.set_mode('focus', 2 * 3600)
    m.pause(True, 9 * 3600)
    asleep[0] = 3 * 3600                                             # 3 hours with the lid shut
    scheduler.advance(60 * 1000)
    assert m.snoozed == {} and nid in m.held_back and m.mode == 'normal' and m.paused
    asleep[0] = 9 * 3600
    scheduler.advance(60 * 1000)
    assert not m.paused and nid in m.displayed


def test_a_clock_set_back_does_not_put_off_the_end_of_a_pause(make_manager, monkeypatch):
    m, scheduler, *_ = make_manager()
    m.pause(True, 600)
    real = time.time
    monkeypatch.setattr('notifyd.manager.time.time', lambda: real() - 86400)
    scheduler.advance(601 * 1000)
    assert not m.paused


def test_a_cancelled_timed_pause_stays_cancelled(make_manager):
    m, scheduler, *_ = make_manager()
    m.pause(True, 600)
    scheduler.advance(300 * 1000)                                    # its timer has been set again by now
    m.pause(True)
    scheduler.advance(600 * 1000)
    assert m.paused


@pytest.mark.parametrize('config', ['group-by: [app]', 'rate-limit: {count: 1, per: 10s}', 'stack-duplicates: true'])
def test_a_snoozed_one_does_not_swallow_new_ones(make_manager, config):
    m, scheduler, *_ = make_manager(config + '\ntimeout: never\n')
    m.notify('chat', summary='same')
    snoozed = m.notify('chat', summary='same')                       # with rate-limit: the flood card
    m.snooze(snoozed, 3600)
    new = m.notify('chat', summary='same')
    assert new != snoozed and new in m.displayed and list(m.snoozed) == [snoozed]
    scheduler.advance(3601 * 1000)
    assert {new, snoozed} <= set(m.displayed)


def test_a_snoozed_one_that_turns_critical_shows(make_manager):
    m, *_ = make_manager('timeout: never')
    nid = m.notify('disk', summary='80% full', hints={'x-dunst-stack-tag': 'disk'})
    m.snooze(nid, 3600)
    m.notify('disk', summary='90% full', hints={'x-dunst-stack-tag': 'disk'})
    assert nid in m.snoozed                                           # its own update: still hidden
    m.pause(True)                                                     # a pause lets critical ones through
    m.notify('disk', summary='full', hints={'x-dunst-stack-tag': 'disk', 'urgency': 2})
    assert nid in m.displayed and m.snoozed == {}
    m.snooze(nid, 3600)                                               # snoozed while critical: it was seen
    m.notify('disk', summary='still full', hints={'x-dunst-stack-tag': 'disk', 'urgency': 2})
    assert nid in m.snoozed
    m.close(nid)
    again = m.notify('disk', summary='ok')
    m.snooze(again, 3600)
    m.set_locked(True)
    m.notify('disk', replaces_id=again, summary='full', hints={'urgency': 2})
    assert again in m.held_back and m.snoozed == {}                   # the lock holds critical ones too


def test_a_lesser_one_does_not_replace_a_critical_one_by_group(make_manager):
    m, *_ = make_manager('group-by: [app]\ntimeout: never\n')
    disk = m.notify('c', summary='disk failing', hints={'urgency': 2})
    low = m.notify('c', summary='fyi', hints={'urgency': 0})
    assert low != disk and m.active[disk].summary == 'disk failing'
    assert m.notify('c', summary='fyi 2') == low                      # the lesser ones still group
    assert m.notify('c', summary='disk dead', hints={'urgency': 2}) == disk
    tagged = m.notify('d', summary='full', hints={'urgency': 2, 'x-dunst-stack-tag': 'disk'})
    assert m.notify('d', summary='ok', hints={'x-dunst-stack-tag': 'disk'}) == tagged   # the sender's own update


def test_a_lesser_one_does_not_replace_a_critical_flood_card(make_manager):
    m, *_ = make_manager('rate-limit: {count: 1, per: 10s}\ntimeout: never\n')
    m.notify('c', summary='1')
    flood = m.notify('c', summary='disk failing', hints={'urgency': 2})
    low = [m.notify('c', summary=f'fyi {i}', hints={'urgency': i % 2}) for i in range(4)]
    assert set(low) == {low[0]} and low[0] != flood                   # one other card for all of them
    assert m.active[flood].summary == 'disk failing' and m.active[low[0]].duplicates == 4
    assert m.notify('c', summary='disk dead', hints={'urgency': 2}) == flood
    assert len(m.displayed) == 3


@pytest.fixture
def crashing(tmp_path):
    """crashing(config) -> a Manager on the same state and history each time, as a daemon started again."""
    def start(text='', history=True):
        import io

        from fakes import FakeScheduler, RecordingRenderer
        from notifyd.log import EventLog
        from notifyd.manager import Manager
        m = Manager(load_config(text=text), EventLog(stream=io.StringIO(), color='never'), FakeScheduler(),
                    RecordingRenderer(), history_path=tmp_path / 'history.jsonl' if history else None,
                    state_path=tmp_path / 'state.json')
        m.start()
        return m
    start.file = tmp_path / 'open.json'
    return start


CRITICAL = {'urgency': 2}


def test_what_is_open_at_a_crash_is_in_the_history_and_critical_ones_show_again(crashing):
    m = crashing('max-visible: 2')
    m.notify('chat', summary='normal', body='<b>x</b>')
    m.notify('disk', summary='failing', hints=CRITICAL, actions=['fix', 'Fix'], sender={'process': 'smartd'})
    m.notify('chat', summary='waiting')
    closed = m.notify('chat', summary='closed')
    m.scheduler.advance(50)
    m.close(closed)
    m.scheduler.advance(100)                                          # saved; now it crashes
    assert crashing.file.stat().st_mode & 0o777 == 0o600
    m = crashing()
    assert [(e['summary'], e['closed']) for e in m.history] == [
        ('closed', 'closed'), ('normal', 'crash'), ('waiting', 'crash')]
    assert m.missed == 2
    again, = (m.active[nid] for nid in m.displayed)
    assert (again.summary, again.urgency, again.actions) == ('failing', 2, [('fix', 'Fix')])
    assert again.sender == {'process': 'smartd'}
    assert again.id > max(e['id'] for e in m.history)
    m.close(again.id)                                                 # closed as any other, then a clean stop
    m.shutdown()
    assert not crashing.file.exists()
    m = crashing()
    assert m.displayed == [] and len(m.history) == 4 and m.history[-1]['closed'] == 'closed'


def test_one_kept_open_after_its_time_is_not_missed_twice_by_a_crash(crashing):
    m = crashing('on-expire: hide\ntimeout: 1s\n')
    m.notify('a', summary='seen late', hints=CRITICAL, timeout=1000)
    m.scheduler.advance(1200)
    assert m.missed == 1
    m = crashing()
    assert m.missed == 1 and m.displayed == [] and [e['closed'] for e in m.history] == ['expired']


def test_updates_of_an_open_one_are_saved_less_often(crashing):
    m = crashing()

    def saved():
        return [r['entry']['summary'] for r in json.loads(crashing.file.read_text())]
    nid = m.notify('task', summary='0%')
    m.scheduler.advance(100)
    for percent in range(1, 9):
        m.notify('task', summary=f'{percent}%', replaces_id=nid)
        m.scheduler.advance(1000)
    assert saved() == ['0%']                                          # a live card does not write every second
    m.scheduler.advance(2000)
    assert saved() == ['8%']
    m.notify('task', summary='9%', replaces_id=nid)
    m.notify('chat', summary='new')                                   # one that opens does not wait for that
    m.scheduler.advance(100)
    assert saved() == ['9%', 'new']
    m.notify('task', summary='failed', replaces_id=nid, hints=CRITICAL)
    m.scheduler.advance(100)
    assert saved() == ['failed', 'new']


def test_a_critical_one_shows_again_after_one_crash_only(crashing):
    """It may be what crashes the daemon: the file says so before it is drawn."""
    m = crashing()
    m.notify('disk', summary='failing', hints=CRITICAL)
    m.scheduler.advance(100)
    saved = []

    class Crashing:
        def show(self, n):
            saved.append(json.loads(crashing.file.read_text()))

        def close(self, nid):
            pass
    import io

    from fakes import FakeScheduler
    from notifyd.log import EventLog
    from notifyd.manager import Manager
    state = crashing.file.with_name('state.json')
    Manager(load_config(text=''), EventLog(stream=io.StringIO(), color='never'), FakeScheduler(), Crashing(),
            history_path=crashing.file.with_name('history.jsonl'), state_path=state).start()
    assert [r['restored'] for r in saved[0]] == [True]
    m = crashing()
    assert m.displayed == [] and [(e['summary'], e['closed']) for e in m.history] == [('failing', 'crash')]


def test_held_and_snoozed_ones_come_back_once_after_a_crash(crashing):
    m = crashing()
    m.snooze(m.notify('a', summary='snoozed', hints=CRITICAL), 3600)
    m.pause(True)
    m.notify('a', summary='held')
    m.notify('a', summary='critical', hints=CRITICAL)
    m.scheduler.advance(100)
    m = crashing()
    assert sorted(n.summary for n in m.active.values()) == ['critical', 'held', 'snoozed']
    assert len(m.history) == 0
    m.scheduler.advance(100)
    m = crashing()                                                    # crashed again, with the critical one restored
    assert sorted(n.summary for n in m.active.values()) == ['held', 'snoozed']
    assert [e['summary'] for e in m.history] == ['critical']


def test_what_the_history_does_not_keep_is_not_saved_for_a_crash(crashing):
    m = crashing('rules: [{match: {app: private}, history: {keep: false}}]')
    m.notify('private', summary='code 123456', hints=CRITICAL)
    m.notify('a', summary='volume', hints={'transient': True, 'urgency': 2})
    m.scheduler.advance(100)
    assert not crashing.file.exists()
    m.notify('a', summary='kept')
    m.scheduler.advance(100)
    assert crashing.file.exists()
    m = crashing(history=False)                                       # history.persist: false
    assert not crashing.file.exists() and m.displayed == []           # nor is what an earlier one saved left
    m.notify('a', summary='one', hints=CRITICAL)
    m.scheduler.advance(100)
    assert not crashing.file.exists()


def test_a_burst_is_saved_once(crashing, monkeypatch):
    m = crashing()
    writes = []
    monkeypatch.setattr(m, '_write_open', writes.append)
    for value in range(20):
        m.notify('volume', summary='vol', hints={'value': value, 'x-dunst-stack-tag': 'v'})
    m.scheduler.advance(100)
    assert len(writes) == 1 and writes[0][0]['entry']['summary'] == 'vol'
    m.scheduler.advance(1000)
    assert len(writes) == 1


@pytest.mark.parametrize('text', ['{oops', '5', '[1, {"entry": 2}, {"entry": {"id": "x"}}]', '\xff',
                                  '[{"entry": {"id": 1, "urgency": "critical"}, "record": {"hints": 4}}]'])
def test_a_damaged_crash_file_does_not_stop_the_start(crashing, text):
    crashing.file.write_bytes(text.encode('latin-1'))
    m = crashing()
    assert m.displayed == [] and m.notify('a', summary='one') in m.displayed


def test_a_pause_by_hand_under_an_inhibitor_outlives_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.inhibit('obs')
    m.pause(True)
    again, scheduler, *_ = make_manager(state_path=state)
    scheduler.advance(60 * 1000)                                      # longer than an inhibitor may take
    assert again.paused


def test_restored_and_popped_ones_are_not_a_flood(make_manager, tmp_path):
    state, config = tmp_path / 'state.json', 'rate-limit: {count: 2, per: 10s}'
    m, scheduler, *_ = make_manager(config, state_path=state)
    m.pause(True)
    for i in range(6):
        m.notify('a', summary=f'm{i}')
        scheduler.advance(60 * 1000)
    again, *_ = make_manager(config, state_path=state)
    assert [again.active[nid].summary for nid in again.held_back] == [f'm{i}' for i in range(6)]
    m, *_ = make_manager(config + '\nstack-duplicates: false\n')
    m.close(m.notify('a', summary='x'))
    assert len({m.pop() for _ in range(5)}) == 5


def test_a_restored_one_is_rewritten_once(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    config = ("rules: [{match: {summary: '/^x/'}, summary: '{summary} (on {app})', urgency: low, app: mail}]\n"
              'stack-duplicates: false\n')
    m, *_ = make_manager(config, state_path=state)
    m.pause(True)
    m.notify('a', summary='x', hints={'category': 'im'}, actions=['open', 'Open'])
    m.scheduler.advance(100)
    for _ in range(2):
        m, *_ = make_manager(config, state_path=state)
        n, = m.active.values()
        assert (n.summary, n.app, n.urgency, n.category) == ('x (on a)', 'mail', 0, 'im')
        assert n.actions == [('open', 'Open')]


def test_a_filtered_one_is_restored_as_its_filter_left_it(make_manager, tmp_path):
    state, filters = tmp_path / 'state.json', PendingFilters()
    m, *_ = make_manager('filter: tidy', state_path=state, filter_runner=filters)
    m.pause(True)
    m.notify('a', summary='raw')
    filters.answer(0, {'summary': 'tidied'})
    m.scheduler.advance(100)
    m, *_ = make_manager('filter: tidy', state_path=state, filter_runner=filters)
    assert [n.summary for n in m.active.values()] == ['tidied']


def test_ids_go_on_after_the_history_is_cleared(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    last = [m.notify('a', summary=str(i)) for i in range(5)][-1]
    m.close_all()
    m.forget()                                                        # and then it crashes: no shutdown
    again, *_ = make_manager(state_path=state)
    assert again.notify('b', summary='x') > last
    for bad in ('"x"', '-1', '0', 'null', '1e30', '99999999999'):
        state.write_text(f'{{"next_id": {bad}}}')
        again, *_ = make_manager(state_path=state)
        assert again.notify('b', summary='x') == 1


def test_history_entries_drop_pictures_that_are_gone(tmp_path):
    import io

    from fakes import FakeScheduler, RecordingRenderer
    from notifyd.log import EventLog
    from notifyd.manager import Manager
    thumbs = tmp_path / 'thumbs'
    thumbs.mkdir()
    (thumbs / 'here.png').write_bytes(b'x')
    entries = [{'id': 1, 'thumb': str(thumbs / 'here.png')}, {'id': 2, 'thumb': str(thumbs / 'gone.png')},
               {'id': 3, 'image': str(thumbs / 'gone.png')}, {'id': 4, 'image': '/elsewhere/gone.png'}]
    history = tmp_path / 'history.jsonl'
    history.write_text(''.join(json.dumps(e) + '\n' for e in entries))
    m = Manager(load_config(text=''), EventLog(stream=io.StringIO(), color='never'), FakeScheduler(),
                RecordingRenderer(), history_path=history, thumbs_path=thumbs)
    assert list(m.history) == [entries[0], {'id': 2}, {'id': 3}, entries[3]]


def test_forget_takes_a_list_of_entries(make_manager):
    m, *_ = make_manager()
    for i in range(4):
        m.close(m.notify('a', summary=str(i)))
    assert m.forget(entry=[m.history[0], m.history[2]]) == 2
    assert [e['summary'] for e in m.history] == ['1', '3'] and m.forget(entry=[]) == 0


def test_unsnooze_ends_a_snooze_early(make_manager):
    m, scheduler, *_ = make_manager('timeout: never')
    ids = [m.notify('a', summary=str(i)) for i in range(3)]
    for nid in ids:
        m.snooze(nid, 3600)
    assert m.unsnooze(999) == 0 and m.unsnooze(ids[0]) == 1 and m.displayed == [ids[0]]
    assert m.unsnooze(ids[0]) == 0                                    # it is not snoozed any more
    m.pause(True)
    assert m.unsnooze() == 2 and m.held_back == ids[1:]               # as a new one: held back
    m.pause(False)
    m.close(ids[0])
    scheduler.advance(3601 * 1000)                                    # nothing left to fire
    assert sorted(m.displayed) == ids[1:] and m.snoozed == {}


def test_unforget_puts_back_what_was_last_forgotten(crashing):
    m = crashing()
    for i in range(4):
        m.close(m.notify('a', summary=str(i)))
    texts = lambda: [e['summary'] for e in m.history]                 # noqa: E731
    m.forget(entry=m.history[1])
    assert texts() == ['0', '2', '3'] and m.unforget() == 1 and texts() == ['0', '1', '2', '3']
    assert m.unforget() == 0
    m.forget()
    m.forget(999)                                                     # takes nothing: the last set stays
    m.close(m.notify('a', summary='new'))
    assert m.unforget() == 4 and texts() == ['0', '1', '2', '3', 'new']
    assert [e['summary'] for e in crashing().history] == ['0', '1', '2', '3', 'new']   # in the file too


def test_unforget_keeps_the_thumbnails_and_the_history_size(make_manager, tmp_path):
    thumbs = tmp_path / 'thumbs'
    m, *_ = make_manager('history: {size: 2}\nimage: {size: 50}', thumbs_path=thumbs)
    pixels = (200, 200, 600, False, 8, 3, bytes(200 * 600))
    m.close(m.notify('a', summary='pic', hints={'image-data': pixels}))
    thumb = Path(m.history[0]['thumb'])
    import struct
    assert struct.unpack('>II', thumb.read_bytes()[16:24]) == (100, 100)   # twice as large as drawn
    m.forget()
    m.close(m.notify('a', summary='two'))
    assert thumb.exists()                                             # undo may want it
    assert m.unforget() == 1 and thumb.exists()
    m.forget()
    m.close(m.notify('a', summary='three'))
    m.forget()                                                        # the next set: that one is gone for good
    m.close(m.notify('a', summary='four'))
    assert not thumb.exists()


def test_hidden_ones_stay_hidden_through_updates(make_manager):
    m, _s, renderer, events, closed, actions = make_manager()
    nid = m.notify('a', summary='10%', actions=['stop', 'Stop'], timeout=0)
    assert m.hide(nid) and m.hide(nid) and not m.hide(999)
    assert nid not in m.displayed and renderer.calls[-1] == ('close', nid) and closed == []
    assert [e['state'] for e in m.listing()] == ['hidden'] and m.status()['hidden'] == 1
    renderer.calls.clear()
    m.notify('a', replaces_id=nid, summary='20%', actions=['stop', 'Stop'], timeout=0)
    tagged = m.notify('b', summary='1', hints={'x-dunst-stack-tag': 't'}, timeout=0)
    m.hide(tagged)
    assert m.notify('b', summary='2', hints={'x-dunst-stack-tag': 't'}, timeout=0) == tagged
    assert [c for c in renderer.calls if c[0] in ('show', 'update') and c != ('show', tagged)] == []
    assert m.active[nid].summary == '20%' and m.active[tagged].summary == '2'
    assert m.invoke(nid, 'stop') and actions == [(nid, 'stop')]
    again = m.notify('a', summary='10%', actions=['stop', 'Stop'], timeout=0)
    assert m.close_all() == 1 and again not in m.active and tagged in m.active   # what is on screen only
    assert m.unhide() == 1 and m.displayed == [tagged] and m.hidden == []
    assert 'hidden' in kinds(events) and 'unhidden' in kinds(events)


def test_a_hidden_one_that_turns_critical_shows(make_manager):
    m, *_ = make_manager()
    nid = m.notify('a', summary='running', hints={'urgency': 0}, timeout=0)
    m.hide(nid)
    m.notify('a', replaces_id=nid, summary='FAILED', hints={'urgency': 2})
    assert m.displayed == [nid] and m.hidden == []
    m.hide(nid)                                                       # hidden while critical: it stays so
    m.notify('a', replaces_id=nid, summary='FAILED again', hints={'urgency': 2})
    assert m.displayed == [] and m.hidden == [nid]


def test_a_hidden_one_expires_and_its_place_is_free(make_manager):
    m, s, _r, _e, closed, _a = make_manager('timeout: 5s\nmax-visible: 1\n')
    first, second = m.notify('a', summary='1'), m.notify('a', summary='2')
    s.advance(3000)
    m.hide(first)
    assert m.displayed == [second]
    s.advance(2000)
    assert closed == [(first, EXPIRED)] and m.hidden == []
    m.hide(second)
    m.notify('a', replaces_id=second, summary='2b')                  # an update starts its time again
    s.advance(4999)
    assert second in m.hidden
    m.unhide(second)                                                 # and so does showing it
    s.advance(4999)
    assert m.displayed == [second]
    s.advance(1)
    assert m.displayed == []


STAY = 'timeout: 5s\non-expire: hide\n'


def test_one_kept_open_after_its_time(make_manager):
    m, s, renderer, events, closed, actions = make_manager(STAY + 'max-visible: 1')
    nid = m.notify('chat', summary='Ann', actions=['open', 'Open'])
    after = m.notify('chat', summary='Bob')
    s.advance(5000)
    assert ('close', nid) in renderer.calls and m.displayed == [after]     # its place is free
    assert closed == [] and m.missed == 1 and m.status()['expired'] == 1 and len(m.history) == 0
    assert [(e['id'], e['state']) for e in m.listing()] == [(after, 'shown'), (nid, 'expired')]
    assert m.close_all() == 1 and nid in m.active                          # what is on screen only
    assert m.invoke(nid, 'open') and actions == [(nid, 'open')]            # its button still works
    assert closed[-1] == (nid, DISMISSED) and m.expired == {} and m.missed == 1
    assert 'expired' not in kinds(events)


def test_one_kept_open_really_closes_after_a_day_or_past_the_limit(make_manager, monkeypatch):
    m, s, _r, _e, closed, _a = make_manager(STAY)
    nid = m.notify('a', summary='1')
    s.advance(5000 + 24 * 3600 * 1000 - 1000)
    assert closed == []
    s.advance(1000)
    assert closed == [(nid, EXPIRED)] and m.missed == 1 and m.history[-1]['closed'] == 'expired'   # counted once
    monkeypatch.setattr('notifyd.parked.MAX_EXPIRED', 2)
    ids = [m.notify('a', summary=str(i)) for i in range(4)]
    s.advance(5000)
    assert list(m.expired) == ids[2:] and [i for i, _r in closed[1:]] == ids[:2]
    monkeypatch.setattr('notifyd.parked.MAX_EXPIRED_BYTES', 100)           # large pictures: fewer
    big = m.notify('a', summary='big', hints={'image-data': (5, 5, 20, True, 8, 4, bytes(100))})
    s.advance(5000)
    assert list(m.expired) == [*ids[3:], big]
    m.shutdown()
    assert m.active == {} and closed[-1] == (big, EXPIRED)


def test_one_kept_open_shows_again(make_manager):
    m, s, *_ = make_manager(STAY)
    nid = m.notify('a', summary='10%', hints={'x-dunst-stack-tag': 't'})
    same = m.notify('b', summary='same')
    s.advance(5000)
    assert m.notify('a', summary='20%', hints={'x-dunst-stack-tag': 't'}) == nid and m.displayed == [nid]   # news
    assert m.notify('b', summary='same') != same                           # a repeat is a new message
    s.advance(5000)
    assert m.unhide() == 0 and m.displayed == []                           # not with every hidden one
    assert m.unhide(nid) == 1 and m.displayed == [nid]
    s.advance(5000)
    assert m.hide(nid) and nid in m.expired and m.hide_app('a') == 0
    m.snooze(nid, 60)
    assert nid in m.snoozed and nid not in m.expired
    assert m.close(same) and same not in m.expired


def test_which_ones_are_not_kept_open(make_manager):
    m, s, _r, _e, closed, _a = make_manager(STAY + 'rules:\n- match: {app: secret}\n  history: {keep: false}\n'
                                            '- match: {app: plain}\n  on-expire: close\n')
    ids = [m.notify('a', summary='t', hints={'transient': True}), m.notify('secret', summary='s'),
           m.notify('plain', summary='p')]
    s.advance(5000)
    assert sorted(i for i, _r in closed) == ids and m.expired == {}
    again = m.pop()
    s.advance(5000)
    assert again not in m.active and m.expired == {}


def test_a_hidden_one_kept_open_after_its_time(make_manager):
    m, s, *_ = make_manager(STAY)
    nid = m.notify('a', summary='x')
    m.hide(nid)
    s.advance(5000)
    assert m.hidden == [] and list(m.expired) == [nid]


def test_hide_then_hover_snooze_and_pause(make_manager):
    m, s, *_ = make_manager('timeout: 5s')
    nid = m.notify('a', summary='1')
    m.hold(nid)
    m.hide(nid)                                                      # under the pointer, as a click hides it
    assert m.hovered == {}
    m.snooze(nid, 60)
    assert m.hidden == [] and nid in m.snoozed
    m.hide(nid)
    assert m.snoozed == {} and m.hidden == [nid]
    m.pause()
    m.unhide(nid)
    assert m.displayed == [nid] and m.held_back == m.hidden == []    # asked for: although paused
    m.pause(False)
    assert m.displayed == [nid]
    s.advance(5000)
    assert m.active == {}


def test_hiding_an_app(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, _s, _r, _e, closed, _a = make_manager(state_path=state)
    one, other = m.notify('Tests', summary='1', timeout=0), m.notify('mail', summary='m', timeout=0)
    assert m.hide_app('tests') == 1
    new = m.notify('Tests', summary='2', timeout=0)
    assert m.displayed == [other] and m.hidden == [one, new] and m.status()['hidden_apps'] == ['tests']
    loud = m.notify('Tests', summary='3', hints={'urgency': 2})
    assert m.displayed[0] == loud
    m.shutdown()
    assert {nid for nid, _reason in closed} == {one, new, other, loud}    # none is left without its signal
    m, *_ = make_manager(state_path=state)
    nid = m.notify('Tests', summary='after a restart', timeout=0)
    assert m.hidden == [one, new, nid]                              # those open before are still there
    assert m.unhide_app('TESTS') == 3 and m.displayed == [nid, new, one] and m.status()['hidden_apps'] == []
    assert m.unhide_app('tests') is None
    assert 'tests' not in json.loads(state.read_text())['hidden_apps']
    m.hide_app('x')
    assert m.unhide() == 0 and m.hidden_apps == []                  # everything: apps too
    with pytest.raises(ValueError):
        m.hide_app(' ')


def test_a_click_hides(make_manager):
    m, *_ = make_manager('rules:\n- match: {app: ruled}\n  click: {left: hide}\n')
    for nid in (m.notify('ruled', summary='1'), m.notify('b', summary='2', hints={'x-notifyd-click-hide': True})):
        m.click(nid, 'left')
        assert nid in m.hidden
    plain = m.notify('b', summary='3')
    m.click(plain, 'left')
    assert plain not in m.active


def test_size_position_and_parts_hints(make_manager):
    m, *_ = make_manager('max-width: 400\nhide: [time]\nrules:\n- match: {app: ruled}\n'
                         '  position: {anchor: bottom-left}\n  max-height: 90\n')
    def settings(app, **hints):
        return m.active[m.notify(app, summary=str(hints), hints={f'x-notifyd-{k.replace("_", "-")}': v
                                                                 for k, v in hints.items()})].settings
    got = settings('a', width=200, height=50, position='10,-20', hide_parts='app-name, time,nonsense')
    assert (got['width'], got['max-width'], got['height']) == (200, None, 50)     # over the config's max-width
    assert (got['position']['x'], got['position']['y']) == (10, -20)
    assert set(got['hide']) == {'time', 'app-name'}
    got = settings('ruled', height=50, position='10,20')                          # the rule wins
    assert (got['height'], got['max-height']) == (None, 90)
    assert (got['position']['anchor'], got['position']['x']) == ('bottom-left', None)
    for bad in ({'width': -5}, {'width': 'wide'}, {'height': True}, {'position': 'nowhere'}, {'hide_parts': 3},
                {'click_hide': 'yes'}):
        got = settings('a', **bad)
        assert got['max-width'] == 400 and got['height'] is None and got['position']['x'] is None
        assert got['hide'] == ['time'] and got['click']['left'] == 'dismiss'
    for bad in ('height: -1', 'max-width: wide', 'position: {x: left}', 'click: {left: vanish}'):
        with pytest.raises(ConfigError):
            load_config(text=bad)
    assert load_config(text='position: {anchor: center}\nclick: {left: hide}\n')


def test_locking_takes_everything_off_the_screen(make_manager):
    m, s, r, _e, closed, _a = make_manager('max-visible: 2\ntimeout: 5s\nfullscreen: delay\n')
    full = [False]
    r.fullscreen = lambda: full[0]
    first, second, waiting = (m.notify('a', summary=str(i)) for i in range(3))
    full[0] = True
    late = m.notify('a', summary='film')
    full[0] = False
    assert m.deferred == [late] and m.waiting == [waiting]
    m.set_locked(True)
    assert (m.displayed, m.waiting, m.deferred) == ([], [], [])
    assert m.held_back == [first, second, waiting, late]
    assert [c for c in r.calls if c[0] == 'close'] == [('close', second), ('close', first)]
    r.calls.clear()
    m.notify('a', summary='update', replaces_id=first)
    s.advance(60_000)                                                # no clock runs, nothing comes out
    m.close(second)
    assert r.calls == [] and m.displayed == [] and [nid for nid, _r in closed] == [second]
    m.set_locked(False)
    assert m.displayed == [waiting, first] and m.waiting == [late]
    s.advance(5000)
    assert m.displayed == [late]


def test_unlocking_while_paused_keeps_what_was_on_screen_held(make_manager):
    m, *_ = make_manager()
    nid, urgent = m.notify('a', summary='one'), m.notify('a', summary='two', hints={'urgency': 2})
    m.pause(True)
    m.set_locked(True)
    m.set_locked(False)
    assert m.displayed == [urgent] and m.held_back == [nid]


def test_history_size_0_keeps_nothing_on_disk(tmp_path):
    path = tmp_path / 'history.jsonl'
    entry = {'id': 1, 'summary': 'secret'}
    history = History(0, path)
    history.append(entry)
    assert not path.exists()
    history = History(5, path)
    history.append(entry)
    assert 'secret' in path.read_text()
    history.resize(0)                                              # turned off: what was kept goes too
    assert path.read_text() == '' and len(history) == 0
    path.write_text(json.dumps(entry) + '\n')
    History(0, path)
    assert path.read_text() == ''


@pytest.mark.parametrize('body', ['<' * 1_000_000, '<a href="x" ' * 50_000, '&' * 200_000, 'word ' * 200_000,
                                  'line\n' * 100_000, '<span ' * 100_000, 'code ' * 100_000],
                         ids=['lt', 'links', 'amp', 'words', 'lines', 'spans', 'codes'])
def test_a_huge_body_is_cut_and_costs_little(make_manager, body):
    m, _s, _r, events, *_ = make_manager()
    start = time.monotonic()
    nid = m.notify('a', summary=body, body=body, hints={'x-notifyd-title-end': body})
    assert time.monotonic() - start < 5
    n = m.active[nid]
    assert len(n.summary) < 1100 and len(n.body) < 16_100 and n.body.count('\n') < 500 and len(n.title_end) < 1100
    assert any('shown cut' in e.get('message', '') for e in events)


def test_rewrites_do_not_run_again_on_the_history(make_manager):
    m, *_ = make_manager("rules:\n- match: {app: a}\n  summary: '{summary} (on {app})'\n")
    m.close(m.notify('a', summary='s'))
    entry = m.history[-1]
    assert m.entry_notification(entry).summary == 's (on a)'
    popped = m.pop()
    m.restyle()
    assert m.active[popped].summary == 's (on a)' and m.active[popped].rules == ['a']


def test_pop_shows_it_although_paused_or_hidden(make_manager):
    m, *_ = make_manager()
    m.close(m.notify('a', summary='s'))
    m.hide_app('a')
    m.pause(True)
    nid = m.pop()
    assert m.displayed == [nid] and m.hidden == [] and m.held_back == []
    m.set_locked(True)
    m.close(nid)
    m.pop()
    assert m.displayed == []                                         # not over the lock


def test_pausing_holds_what_waits_for_room(make_manager):
    m, *_ = make_manager('max-visible: 1\ntimeout: never')
    first, second = m.notify('a', summary='1'), m.notify('a', summary='2')
    urgent = m.notify('a', summary='3', hints={'urgency': 2})
    m.pause(True)
    assert m.displayed == [first] and m.waiting == [urgent] and m.held_back == [second]
    m.close(first)
    m.close(urgent)
    assert m.displayed == []
    m.pause(False)
    assert m.displayed == [second]


def test_resuming_over_a_fullscreen_window_still_delays(make_manager):
    m, s, _r, _e, state = fullscreen_manager(make_manager)
    m.pause(True)
    nid = m.notify('a', summary='one')
    m.pause(False)
    assert m.displayed == [] and m.deferred == [nid]
    state[0] = False
    s.advance(1000)
    assert m.displayed == [nid]


def test_a_filters_urgency_and_hints_count(make_manager):
    filters = PendingFilters()
    m, *_ = make_manager(FILTERED + '    sound: false\n', filter_runner=filters)
    nid = m.notify('chat', summary='s')
    filters.answer(0, {'urgency': 'critical', 'hints': {'x-notifyd-width': 600, 'bgcolor': '#ff0000'}})
    n = m.active[nid]
    assert n.timeout == 0 and n.settings['width'] == 600 and n.settings['style']['background'] == '#ff0000'
    assert n.settings['sound'] is False and n.settings['skip'] is False


def test_a_filters_odd_characters_do_not_lose_it(make_manager):
    filters = PendingFilters()
    m, *_ = make_manager(FILTERED, filter_runner=filters)
    nid = m.notify('chat', summary='s')
    filters.answer(0, {'summary': 'a\ud800\0b', 'hints': {'x': ['\udfff']}})
    assert m.active[nid].summary == 'a?b' and m.active[nid].hints['x'] == ['?'] and nid in m.displayed


def test_the_body_end_is_kept_and_its_markup_checked(make_manager):
    m, _s, _r, events, *_ = make_manager()
    m.close(m.notify('a', summary='s', body='b', hints={'x-notifyd-body-end': '<b>x'}))
    assert any('x-notifyd-body-end is not valid markup' in e.get('message', '') for e in events)
    assert m.active[m.pop()].body_end == '<b>x'


def test_the_image_caption_is_kept_cut_and_its_markup_checked(make_manager):
    m, _s, _r, events, *_ = make_manager()
    m.close(m.notify('a', summary='s', hints={'x-notifyd-image-caption': '<b>x'}))
    assert any('x-notifyd-image-caption is not valid markup' in e.get('message', '') for e in events)
    assert m.active[m.pop()].image_caption == '<b>x'
    assert len(m.active[m.notify('a', summary='s', hints={'x-notifyd-image-caption': 'x' * 5000})].image_caption) < 1100
    assert m.active[m.notify('a', summary='s', hints={'x-notifyd-image-caption': 5})].image_caption == ''


def test_hiding_for_a_while(make_manager):
    m, s, *_ = make_manager('timeout: never')
    nid, other = m.notify('a', summary='1'), m.notify('b', summary='2')
    m.hide(nid, 60)
    m.hide_app('B', 120)
    s.advance(60_000)
    assert m.displayed == [nid] and m.hidden == [other]
    s.advance(60_000)
    assert m.displayed == [other, nid] and m.hidden_apps == [] and m.hide_timers == {}
    m.hide(nid, 60)
    m.hide(nid)                                                      # for good now
    m.hide_app('b', 60)
    m.unhide_app('b')
    assert m.hide_timers == {}
    s.advance(120_000)
    assert m.hidden == [nid]
    m.hide(nid, 60)
    m.hide_app('b', 60)
    m.unhide()
    assert m.hide_timers == {} and set(m.displayed) == {nid, other}
    with pytest.raises(ValueError):
        m.hide_app('b', 31 * 86400)
    assert m.hidden_apps == []


def test_hiding_an_app_for_a_while_outlives_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, *_ = make_manager(state_path=state)
    m.hide_app('Tests', 3600)
    m.hide_app('mail')
    m.shutdown()
    again, s, *_ = make_manager(state_path=state)
    assert again.hidden_apps == ['Tests', 'mail'] and list(again.hidden_until()) == ['tests']
    s.advance(3600_000)
    assert again.hidden_apps == ['mail']
    saved = json.loads(state.read_text())
    saved['hidden_apps'], saved['hidden_until'] = ['Tests', 'mail'], {'tests': time.time() - 5, 'mail': 'odd'}
    state.write_text(json.dumps(saved))
    late, *_ = make_manager(state_path=state)                        # over while notifyd was down
    assert late.hidden_apps == ['mail'] and late.hidden_until() == {}


def test_hidden_ones_outlive_a_restart(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, _s, _r, _e, closed, _a = make_manager('timeout: never', state_path=state)
    tagged = m.notify('hub', summary='1 running', hints={'x-dunst-stack-tag': 'tasks'}, actions=['stop', 'Stop'])
    plain, timed, over = (m.notify('a', summary=text) for text in ('plain', 'timed', 'over'))
    shown = m.notify('a', summary='shown')
    for nid in (tagged, plain):
        m.hide(nid)
    hidden_at = m.active[plain].hidden_at
    m.hide(timed, 3600)
    m.hide(over, 3600)
    m.shutdown()
    assert {nid for nid, why in closed if why == UNDEFINED} == {tagged, plain, timed, over}
    assert (shown, CLOSED) in closed and [e['summary'] for e in m.history] == ['shown']
    saved = json.loads(state.read_text())
    assert [r['summary'] for r in saved['hidden']] == ['1 running', 'plain', 'timed', 'over']
    saved['hidden'][3]['until'] = 1.0                                # its time came while notifyd was down
    saved['hidden'] += ['odd', {'summary': 'bad', 'timeout': 'x'}]
    state.write_text(json.dumps(saved))
    again, s, renderer, *_ = make_manager('timeout: never', state_path=state)
    assert again.hidden == [tagged, plain, timed] and again.active[plain].hidden_at == hidden_at
    assert [again.active[nid].summary for nid in again.displayed] == ['over']
    assert again.active[tagged].actions == [('stop', 'Stop')]
    assert json.loads(state.read_text())['hidden'] == []             # open again: a crash must not double them
    # their senders' updates, by the tag and by the id, leave them hidden
    assert again.notify('hub', summary='2 running', hints={'x-dunst-stack-tag': 'tasks'}) == tagged
    assert again.notify('a', summary='plain 2', replaces_id=plain) == plain
    assert again.hidden == [tagged, plain, timed] and again.active[plain].summary == 'plain 2'
    assert again.notify('a', summary='new') not in (tagged, plain, timed, over, shown)
    s.advance(3601_000)
    assert timed in again.displayed and again.hidden == [tagged, plain]
    assert again.unhide(plain) == 1 and ('show', plain) in renderer.calls


def test_one_a_mode_hid_closes_with_the_daemon(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, _s, _r, _e, closed, _a = make_manager(
        'timeout: never\nrules:\n- match: {mode: focus}\n  skip: true\n', state_path=state)
    nid = m.notify('a', summary='x')
    m.set_mode('focus')
    assert m.hidden == [nid]
    m.shutdown()
    assert (nid, CLOSED) in closed and json.loads(state.read_text())['hidden'] == []


def test_a_click_hides_the_app(make_manager):
    m, *_ = make_manager('click: {middle: hide-app}\ntimeout: never')
    first, second = m.notify('a', summary='1'), m.notify('a', summary='2')
    m.click(first, 'middle')
    assert m.hidden_apps == ['a'] and m.displayed == [] and set(m.hidden) == {first, second}
    nameless = m.notify('', summary='x')
    m.click(nameless, 'middle')
    assert nameless in m.hidden and m.hidden_apps == ['a']


def test_rate_limit_forgets_apps(make_manager, monkeypatch):
    m, s, *_ = make_manager('rate-limit: {count: 1, per: 10s}\ntimeout: never\n')
    for i in range(5):
        m.notify(f'app{i}', summary='1')
    assert len(m.arrivals) == 5
    s.advance(10_001)
    m.notify('new', summary='1')
    assert list(m.arrivals) == ['new']
    monkeypatch.setattr('notifyd.manager.MAX_ARRIVAL_APPS', 3)       # names made up faster than they expire
    for i in range(9):
        m.notify(f'more{i}', summary='1')
    assert list(m.arrivals) == ['more6', 'more7', 'more8']
    card = m.notify('more8', summary='2')
    assert m.active[card].flood                                      # the ones kept still count


@pytest.mark.parametrize('hint, value', [('urgency', float('inf')), ('value', float('-inf')), ('value', float('nan'))])
def test_numbers_that_are_not(make_manager, hint, value):
    m, *_ = make_manager()
    nid = m.notify('a', summary='s', hints={hint: value})
    assert m.active[nid].urgency == 1 and m.active[nid].progress is None


@pytest.mark.parametrize('urgency', [1, 2])
@pytest.mark.parametrize('locked, paused, fullscreen', [
    (locked, paused, full) for locked in (False, True) for paused in (False, True) for full in (False, True)])
def test_every_way_in_asks_whether_one_may_show(make_manager, locked, paused, fullscreen, urgency):
    """A new one, an update, one snoozed, hidden, unlocked or resumed: each is where why_held() says."""
    why = 'locked' if locked else '' if urgency == 2 else 'paused' if paused else 'fullscreen' if fullscreen else ''

    def fresh():
        m, s, r, *_ = make_manager('fullscreen: delay\ntimeout: never\nsnooze-default: 1m')
        r.fullscreen = lambda: False
        return m, s, r

    def block(m, r):
        r.fullscreen = lambda: fullscreen
        m.pause(paused)
        m.set_locked(locked)

    def check(m, nid, what):
        assert m.why_held(m.active[nid]) == why, what
        where = {'': m.displayed, 'fullscreen': m.deferred}.get(why, m.held_back)
        for queue in (m.displayed, m.waiting, m.held_back, m.deferred, m.hidden):
            assert (nid in queue) == (queue is where), what

    def send(m, **kwargs):
        return m.notify('a', summary='s', hints={'urgency': urgency}, **kwargs)
    m, s, r = fresh()
    block(m, r)
    nid = send(m)
    check(m, nid, 'new')
    send(m, replaces_id=nid)
    check(m, nid, 'updated')
    m.snooze(nid)
    s.advance(60_000)
    check(m, nid, 'woken')
    m.hide(nid)
    m.unhide(nid, asked=False)                                       # its time is up; by hand it shows
    check(m, nid, 'unhidden')
    m.set_locked(True)
    m.set_locked(locked)
    check(m, nid, 'unlocked')
    m, s, r = fresh()
    r.fullscreen = lambda: fullscreen
    m.pause()
    nid = send(m)
    m.pause(paused)
    m.set_locked(locked)
    check(m, nid, 'resumed')


def test_one_shown_again_is_held_only_by_the_lock(make_manager):
    m, _s, r, *_ = make_manager('fullscreen: delay\ntimeout: never')
    r.fullscreen = lambda: True
    nid = m.notify('a', summary='s')
    m.close(nid)
    m.pause()
    again = m.pop()
    assert again in m.displayed
    m.set_locked(True)
    assert again in m.held_back
    m.set_locked(False)
    assert again in m.displayed and m.why_held(m.active[again]) == ''


def test_closing_one_hidden_for_a_while_ends_its_timer(make_manager):
    m, *_ = make_manager('timeout: never')
    nid = m.notify('a', summary='s')
    m.hide(nid, 60)
    m.close(nid)
    assert m.hide_timers == {} and m.hidden == []


def test_the_default_action_is_never_snooze_or_copy(make_manager):
    manager, _s, _r, _events, closed, actions = make_manager(
        'click: {right: default-action}\nsnooze-buttons: [10m]')
    nid = manager.notify('a', 0, '', 'Your code is 123456', '', ['yes', 'Yes'], {})
    assert manager.main_action(manager.active[nid]) == 'yes'
    manager.click(nid, 'right')
    assert actions == [(nid, 'yes')]
    nid = manager.notify('a', 0, '', 'Your code is 123456', '', [], {})
    assert manager.main_action(manager.active[nid]) == ''
    manager.click(nid, 'right')                              # nothing to do: closed, as without buttons
    assert nid not in manager.active and closed[-1][0] == nid


def test_a_flood_while_paused_saves_the_state_once_and_stays_fast(make_manager, tmp_path):
    state = tmp_path / 'state.json'
    m, scheduler, *_ = make_manager('stack-duplicates: false', state_path=state)
    m.pause(True)
    writes = []
    save = m._save_state
    m._save_state = lambda: (writes.append(1), save())
    started = time.monotonic()
    for i in range(2000):
        m.notify('app', summary=f's{i}', body='x' * 200)
    elapsed = time.monotonic() - started
    assert len(m.held_back) == 2000 and writes == []             # nothing written per arrival
    scheduler.advance(100)
    assert writes == [1] and len(json.loads(state.read_text())['held']) == 2000
    assert elapsed < 5, f'2000 held-back arrivals took {elapsed:.1f} s'   # 14 s when each wrote the state


def test_rate_limit_keeps_only_the_last_count_arrival_times(make_manager):
    m, scheduler, *_ = make_manager('rate-limit: {count: 3, per: 1h}\nstack-duplicates: false')
    for i in range(50):
        m.notify('chat', summary=f'm{i}')
        scheduler.advance(10)
    assert len(m.arrivals['chat'][0]) == 3


def test_one_folded_into_a_flood_card_does_not_run_the_receive_hook(make_manager):
    m, *_ = make_manager("rate-limit: {count: 2, per: 10s}\nstack-duplicates: false\n"
                                    "rules: [{match: {app: spam}, run: 'echo got'}]\nmax-visible: 20\n")
    for i in range(6):
        m.notify('spam', summary=f'm{i}')
    # two new cards, then the flood card (it runs the hook), the rest fold into it without
    assert len(m.ran) == 3


def test_pop_persistent_undoes_dismissals_newest_first(make_manager):
    m, *_ = make_manager()
    ids = {name: m.notify('powerd', summary=name, timeout=0) for name in ('one', 'two', 'sender')}
    brief = m.notify('powerd', summary='brief', timeout=5000)
    m.click(ids['one'], 'left')
    m.click(ids['two'], 'left')
    m.close(ids['sender'], CLOSED)                                   # its sender took it back: not hidden by hand
    m.click(brief, 'left')
    first, second = m.pop_persistent(), m.pop_persistent()
    assert [m.active[i].summary for i in (first, second)] == ['two', 'one']
    assert m.active[first].timeout == 0                              # it stays again
    assert m.pop_persistent() == 0
    assert [e['summary'] for e in m.history] == ['sender', 'brief']  # what came back left the history
    m.click(first, 'left')
    assert m.active[m.pop_persistent()].summary == 'two'


def test_pop_persistent_brings_back_hidden_ones_as_they_are(make_manager):
    m, *_ = make_manager('click: {left: hide}')
    hidden = m.notify('chat', summary='hidden', timeout=0, actions=['default', 'Open'])
    gone = m.notify('chat', summary='gone', timeout=0)
    m.close(gone, DISMISSED)
    m.history[-1]['closed_at'] -= 60
    m.click(hidden, 'left')
    m.notify('chat', replaces_id=hidden, summary='updated', timeout=0, actions=['default', 'Open'])
    assert m.pop_persistent() == hidden and m.displayed == [hidden]  # the same one, its action still there
    assert m.active[hidden].actions == [('default', 'Open')]
    assert m.active[m.pop_persistent()].summary == 'gone'


def test_pop_persistent_passes_over_one_with_a_newer_version_open(make_manager):
    m, *_ = make_manager("rules:\n- match: {stack-tag: mem}\n  width: 500\n")
    tag = {'x-dunst-stack-tag': 'mem'}
    m.close(m.notify('powerd', summary='old', hints=tag, timeout=0), DISMISSED)
    newer = m.notify('powerd', summary='newer', hints=tag, timeout=0)
    assert m.pop_persistent() == 0 and m.active[newer].summary == 'newer'
    beside = m.pop()                                                 # asked for by hand: next to it
    assert beside != newer and set(m.displayed) == {beside, newer}
    m.close(beside, CLOSED)
    m.close(newer, DISMISSED)
    again = m.pop_persistent()
    assert m.active[again].summary == 'newer' and m.active[again].settings['width'] == 500
    assert m.notify('powerd', summary='update', hints=tag, timeout=0) == again


def test_pop_persistent_shows_it_while_a_rule_skips_it(make_manager):
    m, *_ = make_manager('rules:\n- match: {mode: focus}\n  skip: true\n')
    m.close(m.notify('a', summary='s', timeout=0), DISMISSED)
    m.set_mode('focus')
    assert m.displayed == [m.pop_persistent()]


def test_a_persistent_ones_thumbnail_outlives_its_history_entry(make_manager, tmp_path):
    m, *_ = make_manager('', thumbs_path=tmp_path / 'thumbs')
    m.close(m.notify('a', summary='s', hints={'image-data': image_data(4, 4)}, timeout=0), DISMISSED)
    thumb = Path(m.history[-1]['thumb'])
    nid = m.pop(entry=m.history[-1])                                 # as a click in the center does
    assert len(m.history) == 0 and thumb.exists() and m.active[nid].timeout == 0
    m.close(nid, DISMISSED)
    assert thumb.exists()


def test_put_away_hides_what_a_click_hides(make_manager):
    m, *_ = make_manager()
    task = m.notify('Claude Code', summary='tests', timeout=0, actions=['stop', 'Stop'],
                    hints={'x-notifyd-click-hide': True})
    plain = m.notify('powerd', summary='disk', timeout=0)
    assert m.put_away(plain) and plain not in m.active and m.history[-1]['closed'] == 'dismissed'
    assert m.put_away(task) and m.hidden == [task]
    m.notify('Claude Code', replaces_id=task, summary='tests 50%', timeout=0, actions=['stop', 'Stop'],
             hints={'x-notifyd-click-hide': True})
    assert m.displayed == []                                         # its update stays off the screen
    m.history[-1]['closed_at'] -= 60
    assert m.pop_persistent() == task and m.active[task].actions == [('stop', 'Stop')]
    assert not m.put_away(999)


def test_what_was_missed_since_the_last_opening_is_unread(make_manager, tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr('time.time', lambda: now[0])
    state = tmp_path / 'state.json'
    m, s, *_ = make_manager('timeout: 5s\nrules: [{match: {app: stay}, on-expire: hide}]\n', state_path=state)

    def unread():
        return [e['summary'] for e in [*m.listing(), *m.history] if m.is_unread(e)]

    def expire(app, summary):
        now[0] += 10
        m.notify(app, summary=summary)
        s.advance(5000)
    expire('a', 'before')
    m.seen()
    assert unread() == ['before'] and m.missed == 0
    now[0] += 10
    m.close(m.notify('a', summary='dismissed'), DISMISSED)
    expire('a', 'gone')
    expire('stay', 'open')
    now[0] += 10
    m.seen()
    assert unread() == ['open', 'gone']
    nid, = m.expired
    now[0] += 10
    m.seen()
    assert unread() == []
    now[0] += 10
    m.close(nid, EXPIRED)                                              # its day is over: not missed again
    assert unread() == []
    m, *_ = make_manager(state_path=state)
    assert m.seen_at == 1060


def test_a_popped_one_keeps_its_group(make_manager):
    m, *_ = make_manager("rules: [{match: {app: web}, group: '{summary}'}]")
    m.close(m.notify('web', summary='x.org'))
    assert m.history[-1]['group'] == 'x.org'
    nid = m.pop()
    assert m.active[nid].group == 'x.org'


def test_unhiding_by_hand_shows_it_although_paused(make_manager):
    m, scheduler, *_ = make_manager('max-visible: 0\nrules: [{match: {app: late}, on-expire: hide, timeout: 1s}]')
    byid, app, undone, timed = (m.notify(name, summary=name, timeout=0) for name in ('id', 'app', 'undone', 'timed'))
    late = m.notify('late', summary='late')
    scheduler.advance(1500)
    assert late in m.expired
    m.pause(True)
    for nid in (byid, app, timed, undone):
        m.hide(nid)
    m._hide_until(timed, time.time() + 60)
    assert m.unhide(byid) == 1 and byid in m.displayed
    assert m.unhide_app('app') == 1 and app in m.displayed
    assert m.unhide(late) == 1 and late in m.displayed
    m.active[undone].hidden_at = time.time() + 5                        # the last one hidden
    assert m.pop_persistent() == undone and undone in m.displayed
    m.unhide(timed, asked=False)                                        # as its --for ending does
    assert m.held_back == [timed]


def test_unhiding_by_hand_waits_for_the_lock(make_manager):
    m, *_ = make_manager()
    nid = m.notify('a', summary='x', timeout=0)
    m.hide(nid)
    m.locked = True
    m.unhide(nid)
    assert m.held_back == [nid] and m.displayed == []
