"""`notifyd completion zsh|bash|fish`: completion scripts generated from the argparse tree.

Arguments may carry `.complete`: 'files', 'commands' (notifyd's own commands), one of SOURCES (asked
of notifyd as the user types), or a list of words suggested but not enforced (DURATIONS, anchors);
choices complete as themselves.
"""

import argparse
from dataclasses import dataclass, field

# what completes from the running notifyd (or the installed presets), and the command that lists it; the
# DESCRIBED ones print VALUE, a tab and a description
SOURCES = {
    'presets': 'notifyd presets --names',
    'ids': 'notifyd ctl list --ids',
    'history': 'notifyd ctl history --ids',
    'rules': 'notifyd ctl rule --names',
    'apps': 'notifyd ctl history --apps',
    'modes': 'notifyd ctl mode --names',
}
DESCRIBED = {'ids': 'notification', 'history': 'closed notification'}
DURATIONS = ['30s', '5m', '10m', '30m', '1h', '2h', '8h', '1d', '1w']


@dataclass
class Option:
    flags: list
    help: str
    takes_value: bool
    repeat: bool
    choices: list | None
    complete: str | None
    metavar: str


@dataclass
class Positional:
    name: str
    help: str
    optional: bool
    many: bool
    choices: list | None
    complete: str | None


@dataclass
class Command:
    path: list
    help: str = ''
    options: list = field(default_factory=list)
    positionals: list = field(default_factory=list)
    commands: dict = field(default_factory=dict)


def walk(parser, path=('notifyd',), help_text=''):
    node = Command(path=list(path), help=help_text)
    for action in parser._actions:
        if action.help == argparse.SUPPRESS:
            continue
        if isinstance(action, argparse._SubParsersAction):
            helps = {choice.dest: choice.help for choice in action._choices_actions}
            for name, sub in action.choices.items():
                node.commands[name] = walk(sub, (*path, name), helps.get(name) or '')
            continue
        choices = [str(c) for c in action.choices] if action.choices else None
        complete = getattr(action, 'complete', None)
        if isinstance(complete, (list, tuple)):
            choices, complete = [str(word) for word in complete], None
        if action.option_strings:
            node.options.append(Option(
                flags=list(action.option_strings), help=action.help or '', takes_value=action.nargs != 0,
                repeat=isinstance(action, argparse._AppendAction), choices=choices, complete=complete,
                metavar=str(action.metavar or action.dest).lower()))
        else:
            node.positionals.append(Positional(
                name=str(action.metavar or action.dest).lower(), help=action.help or '',
                optional=action.nargs in ('?', '*'), many=action.nargs in ('*', '+'), choices=choices,
                complete=complete))
    return node


def all_nodes(node):
    yield node
    for child in node.commands.values():
        yield from all_nodes(child)


def script(shell, parser, name='notifyd'):
    """The completion script for SHELL of command NAME (notifyd, or notifyd-send) from its PARSER."""
    root = walk(parser, (name,))
    return {'bash': bash, 'zsh': zsh, 'fish': fish}[shell](root)


def _ident(root):
    """notifyd-send -> notifyd_send: the prefix of the script's functions and variables."""
    return root.path[0].replace('-', '_')


def _generator(root, shell):
    name = root.path[0]
    return f'{name} completion {shell}' if name == 'notifyd' else f'{name} --completion {shell}'


# -- bash ------------------------------------------------------------------------

def _bash_quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def bash(root):
    name, p = root.path[0], _ident(root)
    cmds, opts, valued, optcomp, poscomp = [], [], [], [], []
    for node in all_nodes(root):
        key = ' '.join(node.path)
        if node.commands:
            cmds.append(f'  [{_bash_quote(key)}]={_bash_quote(" ".join(node.commands))}')
        opts.append(f'  [{_bash_quote(key)}]={_bash_quote(" ".join(f for o in node.options for f in o.flags))}')
        valued.append(f'  [{_bash_quote(key)}]='
                      f'{_bash_quote(" ".join(f for o in node.options if o.takes_value for f in o.flags))}')
        for option in node.options:
            what = _bash_what(option.choices, option.complete)
            if option.takes_value and what:
                for flag in option.flags:
                    optcomp.append(f'  [{_bash_quote(key + " " + flag)}]={_bash_quote(what)}')
        for index, positional in enumerate(node.positionals):
            what = _bash_what(positional.choices, positional.complete)
            if what:
                poscomp.append(f'  [{_bash_quote(f"{key} {index}")}]={_bash_quote(what)}')
                if positional.many:
                    for later in range(index + 1, index + 8):
                        poscomp.append(f'  [{_bash_quote(f"{key} {later}")}]={_bash_quote(what)}')
    tables = (
        f'declare -gA _{p}_cmds=(\n' + '\n'.join(cmds) + '\n)\n'
        f'declare -gA _{p}_opts=(\n' + '\n'.join(opts) + '\n)\n'
        f'declare -gA _{p}_valued=(\n' + '\n'.join(valued) + '\n)\n'
        f'declare -gA _{p}_optcomp=(\n' + '\n'.join(optcomp) + '\n)\n'
        f'declare -gA _{p}_poscomp=(\n' + '\n'.join(poscomp) + '\n)\n'
    )
    return f'''# bash completion for {name} (generated by `{_generator(root, 'bash')}`)
{tables}
_{p}_values() {{
  local what=$1 cur=$2
  case $what in
    files) compopt -o filenames 2>/dev/null; COMPREPLY=($(compgen -f -- "$cur")) ;;
{_bash_sources()}
    commands)  # after `help`: the commands of the deepest command typed so far (help ctl <TAB>: ctl's)
      local key={name} w after=0
      for w in "${{COMP_WORDS[@]:1:COMP_CWORD-1}}"; do
        [[ $after == 1 && -n ${{_{p}_cmds["$key $w"]+x}} ]] && key="$key $w"
        [[ $w == help ]] && after=1
      done
      COMPREPLY=($(compgen -W "${{_{p}_cmds[$key]}}" -- "$cur")) ;;
    choices:*) COMPREPLY=($(compgen -W "${{what#choices:}}" -- "$cur")) ;;
  esac
}}

_{p}() {{
  local cur=${{COMP_WORDS[COMP_CWORD]}} prev=${{COMP_WORDS[COMP_CWORD-1]}}
  local path={name} word i skip=0 npos=0
  COMPREPLY=()
  for ((i = 1; i < COMP_CWORD; i++)); do
    word=${{COMP_WORDS[i]}}
    if ((skip)); then skip=0; continue; fi
    if [[ $word == -* ]]; then
      [[ " ${{_{p}_valued[$path]}} " == *" $word "* ]] && skip=1
      continue
    fi
    if [[ -n ${{_{p}_cmds[$path]}} && " ${{_{p}_cmds[$path]}} " == *" $word "* ]]; then
      path="$path $word"; npos=0
    else
      ((npos++))
    fi
  done
  if [[ " ${{_{p}_valued[$path]}} " == *" $prev "* ]]; then
    _{p}_values "${{_{p}_optcomp[$path $prev]}}" "$cur"
    return
  fi
  if [[ $cur == -* ]]; then
    COMPREPLY=($(compgen -W "${{_{p}_opts[$path]}}" -- "$cur"))
  elif [[ -n ${{_{p}_cmds[$path]}} ]]; then
    COMPREPLY=($(compgen -W "${{_{p}_cmds[$path]}}" -- "$cur"))
  else
    _{p}_values "${{_{p}_poscomp[$path $npos]}}" "$cur"
  fi
}}
complete -F _{p} {name}
'''


def _bash_sources():
    lines = []
    for kind, command in SOURCES.items():
        cut = ' | cut -f1' if kind in DESCRIBED else ''
        lines.append(f'    {kind}) local IFS=$\'\\n\'\n'
                     f'      COMPREPLY=($(compgen -W "$({command} 2>/dev/null{cut})" -- "$cur")) ;;')
    return '\n'.join(lines)


def _bash_what(choices, complete):
    if complete:
        return complete
    if choices:
        return 'choices:' + ' '.join(choices)
    return ''


# -- zsh -------------------------------------------------------------------------

def _zsh_help(text):
    return (text.replace('\\', '\\\\').replace('[', '\\[').replace(']', '\\]').replace("'", "'\\''")
            .replace('\n', ' '))


def _zsh_message(text):
    return text.replace(':', '\\:').replace("'", "'\\''")


def _zsh_action(choices, complete, p):
    if complete == 'files':
        return '_files'
    if complete in SOURCES:
        return f'_{p}_{complete}'
    if complete == 'commands':
        return f'_{p}_cmd_{p}_commands'
    if choices:
        return '(' + ' '.join(choices) + ')'
    return ' '


def _zsh_function(node, p):
    return f'_{p}_cmd_' + '_'.join(part.replace('-', '_') for part in node.path)


def _zsh_option(option, p):
    help_text = _zsh_help(option.help)
    value = ''
    if option.takes_value:
        value = f':{_zsh_message(option.metavar)}:{_zsh_action(option.choices, option.complete, p)}'
    star = '*' if option.repeat else ''
    if len(option.flags) == 1:
        return f"'{star}{option.flags[0]}[{help_text}]{value}'"
    exclusive = '' if option.repeat else '(' + ' '.join(option.flags) + ')'
    return f"'{exclusive}{star}'{{{','.join(option.flags)}}}'[{help_text}]{value}'"


def _zsh_sources(p):
    out = []
    for kind, command in SOURCES.items():
        label = DESCRIBED.get(kind, kind.rstrip('s'))
        tab = "  values=(${values//$'\\t'/:})\n" if kind in DESCRIBED else ''
        out.append(f'_{p}_{kind}() {{\n  local -a values=(${{(f)"$({command} 2>/dev/null)"}})\n'
                   f"  values=(${{values//:/\\\\:}})\n{tab}  _describe -t {kind} '{label}' values\n}}\n\n")
    return ''.join(out)


def zsh(root):
    command, p = root.path[0], _ident(root)
    functions = []
    for node in all_nodes(root):
        name = _zsh_function(node, p)
        specs = [_zsh_option(option, p) for option in node.options]
        if node.commands:
            listing = '\n'.join(f"    '{cmd}:{_zsh_help(child.help).replace(':', chr(92) + ':')}'"
                                for cmd, child in node.commands.items())
            functions.append(f'{name}_commands() {{\n  local -a commands=(\n{listing}\n  )\n'
                             f"  _describe -t commands command commands\n}}\n")
            cases = '\n'.join(f'        {cmd}) {_zsh_function(child, p)} ;;' for cmd, child in node.commands.items())
            specs += [f"': :{name}_commands'", "'*:: :->args'"]
            body = ('  local curcontext="$curcontext" state line\n  typeset -A opt_args\n'
                    '  _arguments -C \\\n    ' + ' \\\n    '.join(specs) + ' && return\n'
                    f'  case $state in\n    args)\n'
                    # the context fzf-tab's previews read: notifyd-ctl, then notifyd-ctl-history
                    f'      curcontext="${{curcontext%:*:*}}:{"-".join(node.path)}-$words[1]:"\n'
                    f'      case $words[1] in\n{cases}\n      esac ;;\n  esac\n')
        else:
            for positional in node.positionals:
                colons = '*:' if positional.many else ('::' if positional.optional else ':')
                specs.append(f"'{colons}{_zsh_message(positional.name)}:"
                             f"{_zsh_action(positional.choices, positional.complete, p)}'")
            body = '  _arguments \\\n    ' + ' \\\n    '.join(specs) + '\n' if specs else '  _message "no arguments"\n'
        functions.append(f'{name}() {{\n{body}}}\n')
    return (f'#compdef {command}\n# zsh completion for {command} (generated by `{_generator(root, "zsh")}`)\n\n'
            + _zsh_sources(p) + '\n'.join(functions) +
            f'\n_{command}() {{\n  _{p}_cmd_{p} "$@"\n}}\n\n'
            f'if [[ $zsh_eval_context[-1] == loadautofunc ]]; then\n  _{command} "$@"\nelse\n'
            f'  compdef _{command} {command}\nfi\n')


# -- fish ------------------------------------------------------------------------

def _fish_quote(text):
    return "'" + text.replace('\\', '\\\\').replace("'", "\\'") + "'"


def _fish_values(choices, complete):
    if complete == 'files':
        return '-r -F'
    if complete in SOURCES:
        return f"-x -a '({SOURCES[complete]} 2>/dev/null)'"
    if complete == 'commands':
        return None
    if choices:
        return '-x -a ' + _fish_quote(' '.join(choices))
    return '-x'


def fish(root):
    name, p = root.path[0], _ident(root)
    paths = [' '.join(node.path) for node in all_nodes(root)]
    lines = [
        f'# fish completion for {name} (generated by `{_generator(root, "fish")}`)',
        f'complete -c {name} -f',
        f'set -g __{p}_paths ' + ' '.join(_fish_quote(path) for path in paths),
        f'function __{p}_path',
        f'    set -l path {name}',
        '    for token in (commandline -opc)[2..-1]',
        "        string match -q -- '-*' $token; and continue",
        f'        contains -- "$path $token" $__{p}_paths; and set path "$path $token"',
        '    end',
        '    echo $path',
        'end',
        f'function __{p}_is',
        f'    test (__{p}_path) = "$argv[1]"',
        'end',
    ]
    lines += [
        f'function __{p}_help_topic',      # after `help`: the deepest command typed so far
        '    set -l path ' + name,
        '    set -l after 0',
        '    for token in (commandline -opc)[2..-1]',
        f'        test $after = 1; and contains -- "$path $token" $__{p}_paths; and set path "$path $token"',
        '        test "$token" = help; and set after 1',
        '    end',
        '    echo $path',
        'end',
    ]
    for node in all_nodes(root):
        condition = "-n " + _fish_quote(f'__{p}_is "' + ' '.join(node.path) + '"')
        for cmd, child in node.commands.items():
            lines.append(f'complete -c {name} {condition} -a {cmd} -d {_fish_quote(child.help)}')
        for option in node.options:
            parts = []
            for flag in option.flags:
                if flag.startswith('--'):
                    parts.append(f'-l {flag[2:]}')
                elif len(flag) == 2:
                    parts.append(f'-s {flag[1]}')
                else:
                    parts.append(f'-o {flag[1:]}')
            values = _fish_values(option.choices, option.complete) if option.takes_value else ''
            lines.append(f'complete -c {name} {condition} {" ".join(parts)} {values} '
                         f'-d {_fish_quote(option.help)}'.replace('  ', ' '))
        for positional in node.positionals:
            if positional.complete == 'commands':
                for topic in (t for t in all_nodes(root) if t.commands):
                    path = ' '.join(topic.path)
                    when = _fish_quote(f'__{p}_is "{" ".join(node.path)}"; and test (__{p}_help_topic) = "{path}"')
                    for cmd, child in topic.commands.items():
                        lines.append(f'complete -c {name} -n {when} -a {cmd} -d {_fish_quote(child.help)}')
                continue
            values = _fish_values(positional.choices, positional.complete)
            if values and values != '-x':
                lines.append(f'complete -c {name} {condition} {values} -d {_fish_quote(positional.help)}')
    return '\n'.join(lines) + '\n'
