import fcntl
import json
import os
from pathlib import Path
import threading
import shlex
import subprocess
import sys

import objc
from AppKit import (NSApplication, NSApplicationActivationPolicyRegular, NSWindow, NSBackingStoreBuffered,
                    NSWindowStyleMaskTitled, NSWindowStyleMaskClosable, NSWindowStyleMaskMiniaturizable,
                    NSWindowStyleMaskResizable, NSMakeRect, NSMenu, NSMenuItem, NSStatusBar,
                    NSVariableStatusItemLength, NSOpenPanel, NSModalResponseOK, NSWorkspace,
                    NSAlert, NSImage)
from Foundation import NSObject, NSURL
from WebKit import WKWebView, WKWebViewConfiguration
from PyObjCTools import AppHelper
from .core import History
from .monitor import Monitor
from .coverage import discover
from .recovery import Recovery
from .intelligence import compare, investigate
from .sources import Sources
from .runs import Runs

HOME = Path(os.environ.get('CONTROLZ_DATA_DIR', str(Path.home() / 'Library/Application Support/ControlZ')))


class Delegate(NSObject):
    def applicationDidFinishLaunching_(self, notification):
        self.history = History(HOME)
        self.recovery = Recovery(self.history)
        self.runs = Runs(HOME)
        self.cached_state = self.history.state()
        self.enrollment = {}
        self.discovery_home = os.environ.get('CONTROLZ_DISCOVERY_HOME')
        if self.discovery_home:
            home = Path(self.discovery_home)
            sources = Sources(self.history, home, [home / 'Applications'], [home / 'Cellar'])
            self.monitor = Monitor(self.history, sources)
        else:
            self.monitor = Monitor(self.history)
        self.monitor.start()
        self.jobs = threading.Lock()
        menu = NSMenu.alloc().init()
        item = NSMenuItem.alloc().init()
        menu.addItem_(item)
        submenu = NSMenu.alloc().initWithTitle_('ControlZ')
        submenu.addItemWithTitle_action_keyEquivalent_('About ControlZ', 'about:', '')
        submenu.addItem_(NSMenuItem.separatorItem())
        submenu.addItemWithTitle_action_keyEquivalent_('Quit ControlZ', 'terminate:', 'q')
        item.setSubmenu_(submenu)
        editItem = NSMenuItem.alloc().init()
        edit = NSMenu.alloc().initWithTitle_('Edit')
        for title, selector, key in [('Copy', 'copy:', 'c'), ('Paste', 'paste:', 'v'), ('Select All', 'selectAll:', 'a')]:
            edit.addItemWithTitle_action_keyEquivalent_(title, selector, key)
        editItem.setSubmenu_(edit)
        menu.addItem_(editItem)
        NSApplication.sharedApplication().setMainMenu_(menu)
        self.status = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.status.button().setTitle_('↶')
        self.status.button().setToolTip_('ControlZ · Your Mac, with a way back')
        statusMenu = NSMenu.alloc().init()
        show = statusMenu.addItemWithTitle_action_keyEquivalent_('Open ControlZ', 'show:', '')
        show.setTarget_(self)
        statusMenu.addItem_(NSMenuItem.separatorItem())
        statusMenu.addItemWithTitle_action_keyEquivalent_('Quit ControlZ', 'terminate:', '')
        self.status.setMenu_(statusMenu)
        config = WKWebViewConfiguration.alloc().init()
        config.userContentController().addScriptMessageHandler_name_(self, 'controlz')
        self.web = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, 1200, 800), config)
        self.web.setNavigationDelegate_(self)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 1200, 800), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
            NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable, NSBackingStoreBuffered, False)
        self.window.setTitle_('ControlZ — Validation' if os.environ.get('CONTROLZ_DATA_DIR') else 'ControlZ')
        self.window.setMinSize_((940, 650))
        self.window.setReleasedWhenClosed_(False)
        self.window.setContentView_(self.web)
        self.window.center()
        ui = Path(__file__).parent / 'ui'
        self.web.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(ui / 'index.html')), NSURL.fileURLWithPath_(str(ui)))
        self.show_(None)

    def webView_didFinishNavigation_(self, web, navigation):
        if '--smoke-test' in sys.argv:
            AppHelper.callLater(2, self.smoke)

    @objc.python_method
    def smoke(self):
        script = "JSON.stringify({title:document.title,ready:window.controlzReady===true,heading:document.querySelector('h1').textContent,width:window.innerWidth,status:document.querySelector('#status').textContent})"
        def complete(result, error):
            Path('/tmp/controlz-smoke.json').write_text(json.dumps({'result':str(result), 'error':str(error) if error else None}))
            NSApplication.sharedApplication().terminate_(None)
        self.web.evaluateJavaScript_completionHandler_(script, complete)

    def show_(self, sender):
        self.window.makeKeyAndOrderFront_(None)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    def about_(self, sender):
        alert = NSAlert.alloc().init()
        alert.setMessageText_('ControlZ')
        alert.setInformativeText_('Your Mac, with a way back.\nProtected project runs and local file recovery.\nVersion 0.3.0')
        alert.runModal()

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return False

    def applicationWillTerminate_(self, notification):
        self.monitor.stop()

    def webView_decidePolicyForNavigationAction_decisionHandler_(self, web, action, handler):
        handler(1 if action.request().URL().isFileURL() else 0)

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        payload = json.loads(str(message.body()))
        request_id = payload['id']
        command = payload['command']
        if command in ('choose', 'run_prepare'):
            panel = NSOpenPanel.openPanel()
            panel.setCanChooseDirectories_(True)
            panel.setCanChooseFiles_(False)
            panel.setAllowsMultipleSelection_(False)
            panel.setMessage_('Choose a project for this protected run. Eligible files are captured before launch.' if command == 'run_prepare' else 'Choose a folder to protect. ControlZ saves local copies of eligible files from this point forward.')
            if panel.runModal() != NSModalResponseOK:
                self.reply(request_id, None, None)
                return
            payload['path'] = str(panel.URL().path())
        if command == 'permissions':
            NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_('x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles'))
            self.reply(request_id, True, None)
            return
        if command == 'reveal':
            e = self.history.event(payload['event'])
            path = (e['after'] or e['before'])['path']
            NSWorkspace.sharedWorkspace().selectFile_inFileViewerRootedAtPath_(path, '')
            self.reply(request_id, True, None)
            return
        if command == 'state':
            self.reply(request_id, self.read_state(), None)
            return
        def work():
            try:
                with self.jobs:
                    if command == 'state':
                        result = self.read_state()
                    elif command == 'run_prepare':
                        result = self.runs.prepare(payload['path'], self.history.options())
                    elif command == 'run_launch':
                        result = self.launch_run(payload['run'], payload.get('agent', 'claude'))
                    elif command == 'run_detail':
                        result = self.runs.detail(payload['run'])
                        try:
                            self.runs.claude()
                            result['claude_available'] = True
                        except ValueError:
                            result['claude_available'] = False
                    elif command == 'run_finish':
                        result = self.runs.finish(payload['run'])
                    elif command == 'run_discard':
                        self.runs.discard(payload['run'])
                        result = True
                    elif command == 'run_preview':
                        result = self.runs.preview(payload['run'], payload['events'])
                    elif command == 'run_recover':
                        result = self.runs.recover(payload['run'], payload['session'])
                    elif command == 'run_compare':
                        result = self.runs.comparison(payload['run'], payload['event'])
                    elif command == 'run_cancel':
                        result = self.runs.cancel(payload['run'], payload['session'])
                    elif command == 'choose':
                        root = self.history.add_root(payload['path'])
                        self.monitor.watch(root)
                        self.monitor.refresh()
                        result = root
                    elif command == 'remove':
                        self.monitor.unwatch(payload['path'])
                        self.history.remove_root(payload['path'])
                        result = True
                    elif command == 'pause':
                        self.history.paused = not self.history.paused
                        if not self.history.paused:
                            self.monitor.refresh()
                        result = self.history.paused
                    elif command == 'plan':
                        result = self.history.plan(payload['event'])
                    elif command == 'recover':
                        result = self.history.recover(payload['event'])
                    elif command == 'discover':
                        result = discover(self.discovery_home)
                    elif command == 'protect_mac':
                        result = self.protect_mac(payload.get('paths', []))
                    elif command == 'configure':
                        result = self.history.configure(payload['values'])
                    elif command == 'maintenance':
                        result = self.history.maintenance()
                    elif command == 'preview_action':
                        result = self.recovery.preview_action(payload['action'], payload.get('replace', False))
                    elif command == 'preview_events':
                        result = self.recovery.preview(payload['events'], payload.get('replace', False))
                    elif command == 'execute_session':
                        result = self.recovery.execute(payload['session'])
                    elif command == 'cancel_session':
                        result = self.recovery.cancel(payload['session'])
                    elif command == 'compare':
                        result = compare(self.history, payload['event'])
                    elif command == 'investigate':
                        result = investigate(self.history, payload['start'], payload['end'], payload.get('path', ''))
                    elif command == 'audit':
                        result = self.history.integrity_audit()
                    elif command == 'refresh':
                        self.monitor.refresh()
                        result = True
                    else:
                        raise ValueError('Unknown command')
                AppHelper.callAfter(self.reply, request_id, result, None)
            except Exception as e:
                AppHelper.callAfter(self.reply, request_id, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    @objc.python_method
    def read_state(self):
        if self.history.lock.acquire(blocking=False):
            try:
                self.cached_state = self.history.state()
            finally:
                self.history.lock.release()
        result = dict(self.cached_state)
        result['progress'] = dict(self.history.progress)
        result['enrollment'] = dict(self.enrollment)
        result['runs'] = self.runs.list()
        return result

    @objc.python_method
    def launch_run(self, run_id, agent='claude'):
        if self.runs.load(run_id)['status'] != 'ready':
            raise ValueError('Only a ready run can be launched')
        if agent not in ('claude', 'terminal'):
            raise ValueError('Unsupported run agent')
        if agent == 'claude':
            self.runs.claude()
        script = self.runs.folder(run_id) / 'Launch Protected Run.command'
        lines = ['#!/bin/sh', 'umask 077']
        for key in ('PYTHONHOME', 'PYTHONPATH', 'PYTHONNOUSERSITE'):
            if key in os.environ:
                lines.append('export ' + key + '=' + shlex.quote(os.environ[key]))
        # Terminal starts in the same source/bundle environment as this app.
        lines.append('export PYTHONPATH=' + shlex.quote(str(Path(__file__).resolve().parent.parent)))
        command = [sys.executable, '-m', 'controlz.runs', '--home', str(HOME), 'execute', run_id, '--agent', agent]
        lines.append('exec ' + shlex.join(command))
        script.write_text('\n'.join(lines) + '\n')
        script.chmod(0o700)
        subprocess.run(['/usr/bin/open', '-a', 'Terminal', str(script)], check=True)
        return True

    @objc.python_method
    def protect_mac(self, paths):
        allowed = {x['path'] for x in discover(self.discovery_home) if x['available']}
        if any(p not in allowed for p in paths):
            raise ValueError('Choose folders from the current discovery list')
        results = []
        self.enrollment = {'status': 'indexing', 'completed': 0, 'total': len(paths)}
        try:
            for path in paths:
                self.enrollment['current'] = path
                try:
                    if not any(Path(r) == Path(path) or Path(r) in Path(path).parents for r in self.history.roots()):
                        self.monitor.watch(path)  # Observe changes made during the first capture.
                        self.history.add_root(path)
                        self.history.reconcile(path)
                    results.append({'path': path, 'ok': True})
                except Exception as e:
                    self.history.set_coverage(path, 'inaccessible', str(e))
                    results.append({'path': path, 'ok': False, 'error': str(e)})
                self.enrollment['completed'] += 1
            self.monitor.sources.enable()
            self.monitor.watch_inventories()
            self.monitor.sources.refresh()
            self.monitor.refresh()
        finally:
            self.enrollment = {}
        return results

    @objc.python_method
    def reply(self, request_id, result, error):
        self.web.evaluateJavaScript_completionHandler_(f'window.receive({json.dumps(dict(id=request_id, result=result, error=error))})', None)


def main():
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = open(HOME / 'app.lock', 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print('ControlZ is already running. Open it from the menu bar.')
        return
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    delegate = Delegate.alloc().init()
    app.setDelegate_(delegate)
    AppHelper.runEventLoop()

if __name__ == '__main__':
    main()
