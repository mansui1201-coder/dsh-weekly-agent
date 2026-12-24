window.__ModuleLoader__.load({
  id: '@local/weekly-agent',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const NS = 'weekly-agent';
    // Repository owners cloning to another location only need to change this
    // one constant. The workspace is the folder containing this custom bundle.
    const AGENT_HOME = 'D:\\deepseek_workplace\\weekly-agent';
    const AGENT_WORKSPACE = AGENT_HOME.replace(/[\\/][^\\/]+[\\/]?$/, '') || AGENT_HOME;
    const SPEC_PATH = AGENT_HOME + '\\prompts\\instant-weekly.md';
    const ACTION_CLASS = 'dsh-weekly-agent-action';

    const dictionaries = {
      zh: {
        'action.label': '生成周报',
        'action.helper': '选择一个文件夹，立即生成工作周报',
        'action.choosing': '选择目录…',
        'action.creating': '正在打开周报会话…',
        'action.success': '已打开周报会话',
        'action.error': '生成失败，重试',
        'action.errorDetail': '失败：{message}',
        'error.message': '无法打开周报会话：{message}',
      },
      en: {
        'action.label': 'Generate report',
        'action.helper': 'Choose a folder to generate a work report now',
        'action.choosing': 'Choosing folder…',
        'action.creating': 'Opening report session…',
        'action.success': 'Report session opened',
        'action.error': 'Failed — retry',
        'action.errorDetail': 'Failed: {message}',
        'error.message': 'Could not open the report session: {message}',
      },
    };

    const styles = [
      '.' + ACTION_CLASS + ' {',
      '  display: inline-flex; align-items: center; justify-content: center; gap: 6px;',
      '  height: 32px; padding: 0 10px; border-radius: 8px;',
      '  border: 1px solid var(--dsw-alias-border-l1); background: transparent;',
      '  color: var(--dsw-alias-label-secondary); font: inherit; font-size: 13px;',
      '  line-height: 1; white-space: nowrap; cursor: pointer;',
      '  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;',
      '}',
      '.' + ACTION_CLASS + '.rail { width: 32px; padding: 0; }',
      '.' + ACTION_CLASS + ':hover:not(:disabled) {',
      '  background: var(--dsw-alias-bg-layer-1);',
      '  border-color: var(--dsw-alias-border-l2); color: var(--dsw-alias-label-primary);',
      '}',
      '.' + ACTION_CLASS + ':focus-visible {',
      '  outline: 2px solid var(--dsw-alias-brand-primary); outline-offset: 2px;',
      '}',
      '.' + ACTION_CLASS + ':disabled { cursor: wait; opacity: 0.72; }',
      '.' + ACTION_CLASS + '.error {',
      '  color: var(--dsw-alias-state-error-primary);',
      '  border-color: var(--dsw-alias-state-error-primary);',
      '}',
    ].join('\n');

    function ReportIcon() {
      return h(
        'svg',
        {
          width: 18,
          height: 18,
          viewBox: '0 0 24 24',
          fill: 'none',
          stroke: 'currentColor',
          strokeWidth: 1.8,
          strokeLinecap: 'round',
          strokeLinejoin: 'round',
          'aria-hidden': true,
          style: { flex: 'none' },
        },
        h('path', { d: 'M14 3H6a1.8 1.8 0 0 0-1.8 1.8v14.4A1.8 1.8 0 0 0 6 21h12a1.8 1.8 0 0 0 1.8-1.8V9Z' }),
        h('path', { d: 'M14 3v6h5.8' }),
        h('path', { d: 'M8 13h8M8 17h5' }),
      );
    }

    function folderName(path) {
      const clean = String(path).replace(/[\\/]+$/, '');
      return clean.split(/[\\/]/).pop() || clean;
    }

    return {
      inject: ['slots', 'locale', 'uiWorkspace', 'remote', 'remote.session', 'sessions'],
      apply(ctx) {
        ctx.effect(
          () => ctx.locale.register(NS, dictionaries),
          'weekly-agent: action dictionaries',
        );
        const t = ctx.locale.bind(NS);

        function WeeklyReportAction(props) {
          const wide = Boolean(props && props.wide);
          const [phase, setPhase] = React.useState('idle');
          const [problem, setProblem] = React.useState('');

          // Re-render the label when the user's DSH language changes.
          React.useSyncExternalStore(
            (notify) => ctx.locale.subscribe(notify),
            () => ctx.locale.getSnapshot(),
            () => ctx.locale.getSnapshot(),
          );

          const busy = phase === 'choosing' || phase === 'creating';
          const shortProblem = String(problem || '').replace(/\s+/g, ' ').trim().slice(0, 26);
          const label =
            phase === 'choosing' ? t('action.choosing') :
            phase === 'creating' ? t('action.creating') :
            phase === 'success' ? t('action.success') :
            phase === 'error' ? (shortProblem ? t('action.errorDetail', { message: shortProblem }) : t('action.error')) :
            t('action.label');
          const title = phase === 'error' && problem
            ? t('error.message', { message: problem })
            : t('action.helper');

          async function start() {
            if (busy) return;
            setProblem('');
            setPhase('choosing');
            try {
              const selected = await ctx.uiWorkspace.pickDirectory();
              if (!selected) {
                setPhase('idle');
                return;
              }
              setPhase('creating');

              // ClientSessions.create records the new Session in the browser
              // catalog synchronously. Calling the raw Remote here instead can
              // race openSession() before the catalog learns about the Session.
              const sessionId = await ctx.sessions.create({ cwd: AGENT_WORKSPACE });

              const prompt = [
                '这是用户从 DSH 侧边栏的“生成周报”按钮发起的即时任务。',
                '',
                '要在本次立即总结的项目目录（PROJECT_ROOT）：',
                selected,
                '',
                '周报 Agent 自己的目录（WEEKLY_AGENT_HOME）：',
                AGENT_HOME,
                '',
                '请立即阅读并严格遵循以下规范执行一次周报任务：',
                SPEC_PATH,
                '',
                '不要向用户提问，不要创建或修改定时任务。',
                '请先运行规范中的 instant_report.py prepare，再按证据写报告并 finalize。',
              ].join('\n');

              const requestId =
                globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function'
                  ? globalThis.crypto.randomUUID()
                  : 'weekly-' + Date.now() + '-' + Math.random().toString(16).slice(2);
              const prompted = await ctx.remote.session.prompt(
                {
                  requestId,
                  sessionId,
                  mode: 'queue',
                  content: [{ type: 'text', text: prompt }],
                  clientTimeZone:
                    (typeof Intl !== 'undefined' &&
                      Intl.DateTimeFormat &&
                      Intl.DateTimeFormat().resolvedOptions().timeZone) ||
                    'Asia/Shanghai',
                },
                new AbortController().signal,
              );
              if (!prompted.ok) {
                throw new Error(`${prompted.error.code}: ${prompted.error.message}`);
              }

              try {
                await ctx.remote.session.rename({
                  sessionId,
                  title: '周报 · ' + folderName(selected),
                });
              } catch (_) {
                // The title is a convenience; it does not affect report generation.
              }

              ctx.uiWorkspace.openSession(sessionId);
              setPhase('success');
              window.setTimeout(() => {
                setPhase((current) => (current === 'success' ? 'idle' : current));
              }, 3000);
            } catch (reason) {
              const message = reason && reason.message ? reason.message : String(reason);
              setProblem(message);
              setPhase('error');
              console.error('[weekly-agent] immediate report failed:', reason);
              // The sidebar is narrow; show the full failure once so it can
              // be reported and diagnosed instead of hiding it in a tooltip.
              window.alert(t('error.message', { message: message }));
            }
          }

          return h(
            React.Fragment,
            null,
            h('style', { key: 'style' }, styles),
            h(
              'button',
              {
                type: 'button',
                className:
                  ACTION_CLASS +
                  (wide ? '' : ' rail') +
                  (phase === 'error' ? ' error' : ''),
                onClick: start,
                disabled: busy,
                title,
                'aria-label': wide ? undefined : title,
                'aria-busy': busy ? 'true' : undefined,
              },
              h(ReportIcon),
              wide ? h('span', null, label) : null,
              h(
                'span',
                {
                  role: 'status',
                  'aria-live': 'polite',
                  style: {
                    position: 'absolute',
                    width: 1,
                    height: 1,
                    overflow: 'hidden',
                    clip: 'rect(0 0 0 0)',
                    whiteSpace: 'nowrap',
                  },
                },
                label,
              ),
            ),
          );
        }

        ctx.slots.inject('sidebar.footer.action', () =>
          ctx.slots.register(
            {
              name: 'sidebar.footer.action',
              id: 'weekly-agent-generate',
              order: 20,
              label: () => t('action.label'),
            },
            WeeklyReportAction,
          ),
        );
      },
    };
  },
});
