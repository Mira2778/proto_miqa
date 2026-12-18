# This file provides representations of Tandem Tales worlds, and handles related logic.
#
# The majority of the components below are directly associated with elements in the JSON representation and describer logic.
# Some aspects are less directly required:
#  - TT_domain: used to represent common domains between variables, which are derived in WorldModel.load_universe_from.
#       This was done primarily to support one-hot encodings for variable values in a different project.
#  - TT_fact: as above.
#
# The mechanics of story progress are managed with:
#  - TT_StoryState: used to pair related states representing GM knowledge (world) and player awareness (visible).
#  - TT_StoryUpdate: used to pair changes to GM knowledge (action) and player knowledge (visible_change and discovered_change)
#  - TT_StorySequence: used to represent complete stories starting from the initial state.
#
# Note: handling of visibility and the identification of actions available to the player may need to be improved.
import logging
from pathlib import Path
import json
from operator import methodcaller, attrgetter, itemgetter
from dataclasses import dataclass, field
from collections.abc import Sequence
from typing import Any

class Proposition:
    pass

class Conjunction(Proposition):
    def __init__(self, args=None):
        self.args = () if args is None else args
    def __str__(self):
        if len(self.args) == 0:
            return 'True'
        else:
            return ' & '.join(map(str, self.args))
    def __eq__(self, other):
        return isinstance(other, Conjunction) and frozenset(self.args) == frozenset(other.args)
    def __hash__(self):
        return hash(self.args)
    def evaluate_in(self, state):
        return all(map(methodcaller('evaluate_in', state), self.args))

class Disjunction(Proposition):
    def __init__(self, args=None):
        self.args = () if args is None else args
    def __str__(self):
        if len(self.args) == 0:
            return 'False'
        elif len(self.args) == 1:
            return str(self.args[0])
        else:
            return '(' + ' | '.join(map(str, self.args)) + ')'
    def __eq__(self, other):
        return isinstance(other, Disjunction) and frozenset(self.args) == frozenset(other.args)
    def __hash__(self):
        return hash(self.args)
    def evaluate_in(self, state):
        return any(map(methodcaller('evaluate_in', state), self.args))
        
class Negation(Proposition):
    def __init__(self, arg):
        self.arg = arg
    def __str__(self):
        if isinstance(self.arg, (Disjunction, Conjunction)) and len(self.arg.args) > 1:
            return f'!({self.arg})'
        else:
            return f'!{self.arg}'
    def __eq__(self, other):
        return isinstance(other, Negation) and self.arg == other.arg
    def __hash__(self):
        return hash(('negate', self.arg))
    def evaluate_in(self, state):
        return not self.arg.evaluate_in(state)

@dataclass(frozen=True)
class TT_value:
    index : int
    value : str|bool|None
    name : str
    description : str
    def __str__(self):
        return self.name
    def __lt__(self, other):
        if not isinstance(other, TT_value): raise NotImplementedError(f'{self} < {other}')
        return self.index < other.index
    @property
    def is_constant(self):
        return self.index < 0
    def get_context(self):
        if self.is_constant:
            return {'TYPE': 'constant', 'CONSTANT': self, 'NAME': self.name}
        else:
            return {'TYPE': 'entity', 'ENTITY': self, 'NAME': self.name}

@dataclass(frozen=True)
class TT_domain:
    index : int
    values : Sequence[TT_value]
    constants : Sequence[bool|None]
    variables : Sequence[int]
    boolean : bool = False
    def __str__(self):
        return f'domain for {", ".join(map(str, self.values))}'
    def get_fact(self, value):
        if isinstance(value, TT_value):
            if value not in self.values:
                return None
            internal_id = self.values.index(value)
        else:
            internal_id = value
        flipped = None
        if self.boolean:
            flipped_id = (internal_id + 1)%2
            flipped = (self.values[flipped_id], flipped_id)
        return TT_fact(self.index, value, internal_id, flipped)

@dataclass(frozen=True)
class TT_fact:
    domain_id : int
    value : TT_value
    code_index : int
    flipped : Any = field(default=None, compare=False)
    def __str__(self):
        return self.value.name
    @property
    def boolean(self):
        return not self.flipped is None
    def negated(self):
        if self.flipped is None:
            raise RuntimeError('cannot directly negate fact of a non-boolean domain')
        return TT_fact(self.domain_id, *self.flipped, (self.value, self.code_index))

@dataclass(frozen=True)
class TT_signature:
    name : str
    args : Sequence[TT_value]
    def __str__(self):
        return f'{self.name}({", ".join(map(str, self.args))})'
    def get_context(self):
        result = {'NAME': self.name}
        result.update({f'ARG_{i}': arg for i, arg in enumerate(self.args)})
        return result

@dataclass(frozen=True)
class TT_variable:
    index : int
    name : str
    description : str
    domain_id : int
    initial : TT_value
    signature : TT_signature
    offset : int
    width : int
    def __str__(self):
        return self.name
    @property
    def state_idx(self):
        return list(range(self.offset, self.offset + self.width))
    def get_context(self):
        result = {'TYPE': 'variable', 'VARIABLE': self, 'NAME': self.name}
        result.update(self.signature.get_context())
        return result

@dataclass(frozen=True)
class TT_equality(Proposition):
    lhs : TT_variable
    rhs : TT_variable|TT_fact
    def __str__(self):
        return ' == '.join(map(str, (self.lhs, self.rhs)))
    def evaluate_in(self, state):
        l_fact = state.facts[self.lhs.index]
        r_fact = state.facts[self.rhs.index] if isinstance(self.rhs, TT_variable) else self.rhs
        return l_fact == r_fact

@dataclass(frozen=True)
class TT_assignment:
    variable : TT_variable
    fact : TT_fact
    def __str__(self):
        return f'{self.variable} := {self.fact}'
    def get_context(self):
        result = {'TYPE': 'assignment', 'VALUE': self.fact.value}
        result.update(self.variable.signature.get_context())
        return result

@dataclass(frozen=True)
class TT_simple_effect:
    variables : Sequence[TT_variable]
    facts : Sequence[TT_fact]
    def __str__(self):
        return '; '.join(map(str, self.parts))
    @property
    def parts(self):
        return [TT_assignment(var, fact) for var, fact in zip(self.variables, self.facts)]
    def is_empty(self):
        return len(self.facts) == 0

@dataclass(frozen=True)
class TT_effect:
    unconditional : TT_simple_effect
    conditional : Sequence[TT_simple_effect]
    requirements : Sequence[TT_equality|Proposition]
    def __str__(self):
        parts = [str(self.unconditional)] if self.unconditional.variables else []
        for assign, condition in zip(self.conditional, self.requirements):
            if len(assign.variables) > 1:
                parts.append(f'({assign}) when {condition}')
            else:
                parts.append(f'{assign} when {condition}')
        return '; '.join(parts)
    def evaluate_in(self, state):
        if self.conditional:
            variables = list(self.unconditional.variables)
            facts = list(self.unconditional.facts)
            for assign, req in zip(self.conditional, self.requirements):
                if req.evaluate_in(state):
                    variables.extend(assign.variables)
                    facts.extend(assign.facts)
            return TT_simple_effect(tuple(variables), tuple(facts))
        else:
            return self.unconditional

@dataclass(frozen=True)
class TT_action:
    index : int
    name : str
    description : str
    signature : TT_signature
    precondition : Proposition
    effect : TT_effect
    visibility : Proposition
    consenting : Sequence[TT_value]
    player_action : bool
    system_action : bool
    def __str__(self):
        return self.name
    def __eq__(self, other):
        return isinstance(other, TT_action) and self.index == other.index
    def get_context(self):
        result = {'TYPE': 'action', 'ACTION': self, 'NAME': self.name}
        result.update(self.signature.get_context())
        return result

@dataclass(frozen=True)
class TT_ending:
    index : int
    name : str
    description : str
    signature : TT_signature
    precondition : Proposition
    def __str__(self):
        return f'{self.name}: {self.description}'
    def get_context(self):
        result = {'TYPE': 'ending', 'ENDING': self, 'NAME': self.name}
        result.update(self.signature.get_context())
        return result

@dataclass
class TT_state:
    facts : Sequence[TT_fact]
    def state_after(self, simple_effect):
        new_facts = list(self.facts)
        for var, fact in zip(simple_effect.variables, simple_effect.facts):
            new_facts[var.index] = fact
        return TT_state(new_facts)

# Each state of the story defines the truth of the story world in world_state, and also
#    represents the state that is visible to the player.
@dataclass
class TT_StoryState:
    world : WorldModel
    world_state : TT_state
    visible_state : TT_state
    @property
    def world_actions(self):
        return tuple() if self.endings else self.world.get_tt_actions_in(self.world_state)
    @property
    def visible_actions(self):
        return tuple() if self.endings else self.world.get_tt_actions_in(self.visible_state)
    @property
    def endings(self):
        return self.world.get_tt_endings_in(self.world_state)

# When the world state is changed by an action, the player may or may not see the action having happened.
#    This is represented in visible_change.
# Also, an action may change what is visible to the player, leading to discovery of specific facts which
#    must be communicated to the player. These are represented in discovered_change.
@dataclass
class TT_StoryUpdate:
    world : WorldModel
    action : TT_action
    was_visible : bool
    visible_change : TT_simple_effect
    discovered_change : TT_simple_effect

# At each moment that a story is progressing, len(events) == len(story_states) - 1,
#    and each element in events is a TT_action.
# When it ends, they become equal, and the final event is either a TT_ending or None.
@dataclass
class TT_StorySequence:
    world : WorldModel
    story_states : Sequence[TT_StoryState]
    updates : Sequence[TT_StoryUpdate]
    events : Sequence[TT_action|TT_ending|None] # None if it didn't end
    def terminated(self):
        if self.events:
            return self.events[-1] is None or isinstance(self.events[-1], TT_ending)
        else:
            return False
    def __str__(self):
        parts = []
        for event in self.events:
            if event is None:
                parts.append('(halted)')
            else:
                parts.append(str(event))
        return '[' + '; '.join(parts) + ']'
    def get_sentences(self, to='GAME_MASTER'):
        lines = []
        for event in self.events:
            lines.append(self.world.describer.get_sentence(event, to))
        return lines

# The describer is used to form sentences, customized to the individual TandemTales participants, based on the
#    rules and verbs given in the JSON file.
class Describer:
    @classmethod
    def from_json(cls, world, json_data):
        return cls(world, json_data['verbs'], json_data['rules'])
    def __init__(self, world_model, verbs, rules):
        self._world = world_model
        self._verbs = verbs
        self._rules = rules
        self.context_keys = set().union(*(rule['context'].keys() for rule in rules))
    def get_rule(self, context):
        str_context = {key: (value if isinstance(value, str) else value.name) for key, value in context.items() if key in self.context_keys}
        for rule in self._rules:
            if all((str_context.get(key) == value for key, value in rule['context'].items())):
                return rule
        return {}
    def get_template(self, subject, context):
        if hasattr(subject, 'description'):
            default = subject.description
        elif hasattr(subject, 'name'):
            default = subject.name
        else:
            default = str(subject)
        return self.get_rule(context).get('template', default)
    def get_phrase(self, subject, to):
        context = subject.get_context() if hasattr(subject, 'get_context') else {}
        context['TO'] = to
        result = self.get_template(subject, context)
        for key, value in context.items():
            t_key = f'{{{key}}}'
            if t_key in result:
                result = result.replace(t_key, self.get_phrase(value, to))
        for key, tenses in self._verbs.items():
            index = result.find(key)
            while index != -1:
                replacement = tenses['third']
                if index >= 4 and result[index - 4:index - 1].lower() == 'you':
                    replacement = tenses['second']
                result = result[0:index] + replacement + result[index + len(key):]
                index = result.find(key)
        return result
    def get_sentence(self, subject, to):
        result = self.get_phrase(subject, to)
        if result is None or result == '':
            return result
        else:
            result = result[0:1].upper() + result[1:]
            if result[-1] != '.':
                result += '.'
            return result

# The WorldModel represents all the details from the JSON representation, with some small enhancements
# Attributes of interest are:
#    name: the world's name
#    _entities: the world's entities, represented as TT_value instances
#    _constants: False, True, and None equivalents as TT_value instances, used for any TandemTales world
#    _values: the concatenation of _entities + _constants, representing all world values
#    _variables: the world's variables
#    _var_visibility: conditions for whether the player sees each of the world's variables
#    _domains: domains formed of subsets of _values, associated with individual variables
#    PC: the world's player character (always the first entity)
#    _characters: the world's entities that appear in action consenting lists
#    _initial: the world's initial state
#    _actions: the world's actions
#    _endings: the world's endings
class WorldModel:
    @classmethod
    def from_json(cls, json_data, cache_data=None):
        world = cls(json_data['name'])
        #  load_universe_from focuses on entity, variable, and domain information
        world.load_universe_from(json_data)
        # load_logic_from focuses on visibility conditions, actions, and endings
        world.load_logic_from(json_data)
        world.describer = Describer.from_json(world, json_data['describer'])
        return world
    def __init__(self, name):
        self.name = name
        self.FALSE = TT_value(-3, False, 'false', 'false')
        self.TRUE = TT_value(-2, True, 'true', 'true')
        self.NULL = TT_value(-1, None, 'null', 'null')
        self._constants = [self.FALSE, self.TRUE, self.NULL]
    def get_var_equality_pairs(self, entry):
        if entry is None: entry = {'type': 'Constant', 'value': True}
        if isinstance(entry, list): # effect
            pairs = set()
            for part in entry:
                if 'condition' in part:
                    result = self.get_var_equality_pairs(part['condition'])
                    if isinstance(result, set):
                        pairs |= result
            return pairs
        elif entry['type'] in {'Constant', 'Entity'}:
            return self.get_tt_value(entry)
        elif entry['type'] == 'Variable':
            return entry['id']
        elif entry['type'] == 'Proposition' and entry['operator'] == 'EQUALS':
            if len(entry['arguments']) != 2: raise TypeError(f'invalid number of arguments to EQUALS: {len(entry["arguments"])}')
            lhs, rhs = tuple((self.get_var_equality_pairs(a) for a in  entry['arguments']))
            pairs = set()
            if isinstance(lhs, int) and isinstance(rhs, int):
                pairs.add((lhs, rhs))
            return pairs
        elif entry['type'] == 'Proposition':
            processed = tuple((self.get_var_equality_pairs(a) for a in  entry['arguments']))
            pairs = set()
            for arg in entry['arguments']:
                result = self.get_var_equality_pairs(arg)
                if isinstance(result, set):
                    pairs |= result
            return pairs
        else:
            raise NotImplementedError(f'unrecognized condition type: {entry["type"]}')
    def merge_equality_domains(self, json_data, var_domain):
        pairs = set()
        for i, variable in enumerate(json_data['variables']):
            result = self.get_var_equality_pairs(json_data['variable_visibility'][i])
            if isinstance(result, set): pairs |= result
        for i, action in enumerate(json_data['actions']):
            result = self.get_var_equality_pairs(json_data['action_effects'][i])
            if isinstance(result, set): pairs |= result
            result = self.get_var_equality_pairs(json_data['action_preconditions'][i])
            if isinstance(result, set): pairs |= result
            result = self.get_var_equality_pairs(json_data['action_visibility'][i])
            if isinstance(result, set): pairs |= result
        for i, ending in enumerate(json_data['endings']):
            result = self.get_var_equality_pairs(json_data['ending_conditions'][i])
            if isinstance(result, set): pairs |= result
        for vi1, vi2 in pairs:
            merged = var_domain[vi1] | var_domain[vi2]
            if merged != var_domain[vi1]: var_domain[vi1] |= merged
            if merged != var_domain[vi2]: var_domain[vi2] |= merged
    def load_universe_from(self, json_data): # goal is to build out domains
        self._entities = []
        for i, entity in enumerate(json_data['entities']):
            if entity['type'] != 'Entity': raise TypeError(f'cannot load non-Entity type {entity["type"]} as Entity')
            self._entities.append(TT_value(*map(entity.__getitem__, ['id', 'name', 'name', 'description'])))
            self._entities[entity['id']]

        # Derive domains for variables by compiling information from the initial state, action effects, and direct comparisons.
        var_domain = {}
        initial_values = []
        for i, variable in enumerate(json_data['variables']):
            if variable['type'] != 'Variable': raise TypeError(f'cannot load non-Variable type {variable["type"]} as Variable')
            initial = {'type': 'Constant'} if json_data['initial'][i] is None else json_data['initial'][i]
            initial_values.append(self.get_tt_value(initial))
            var_domain[variable['id']] = {initial_values[variable['id']]}
        for i, effect in enumerate(json_data['action_effects']):
            for part in ([] if effect is None else effect):
                var_domain[part['variable']['id']].add(self.get_tt_value(part['value']))
        self.merge_equality_domains(json_data, var_domain)
        domain_to_var = {}
        for var_id, domain in var_domain.items():
            domain_to_var.setdefault(tuple(sorted(domain)), set()).add(var_id)
        var_domain.clear()
        self._domains = []
        for domain, var_ids in domain_to_var.items():
            constants = tuple(filter(lambda v: v.is_constant, domain))
            self._domains.append(TT_domain(len(self._domains), domain, constants, tuple(sorted(var_ids)),
                domain == (self.FALSE, self.TRUE) ))
            for var_id in var_ids:
                var_domain[var_id] = self._domains[-1].index
        offset = 0
        self._variables = []
        for i, variable in enumerate(json_data['variables']):
            sig = self.get_tt_signature(variable['signature'])
            width = len(self._domains[var_domain[variable['id']]].values)
            self._variables.append(TT_variable(*map(variable.__getitem__, ['id', 'name', 'description']),
                var_domain[variable['id']], initial_values[i], sig, offset, width))
            offset += width
            self._variables[variable['id']]
        self._values = self._entities + self._constants
        self.PC = self._entities[0]
        initial_facts = list(map(lambda v: self.get_tt_fact(v, v.initial), self._variables))
        self._initial = TT_state(initial_facts)
        self._say_once = set()
    def load_logic_from(self, json_data):
        self._var_visibility = []
        for i, variable in enumerate(json_data['variables']):
            visibility = self.process_tt_condition(json_data['variable_visibility'][i], outer=True)
            self._var_visibility.append(visibility)
        self._actions = []
        for i, action in enumerate(json_data['actions']):
            effect = self.process_tt_effect(json_data['action_effects'][i])
            precondition = self.process_tt_condition(json_data['action_preconditions'][i], outer=True)
            visibility = self.process_tt_condition(json_data['action_visibility'][i], outer=True)
            sig = self.get_tt_signature(action['signature'])
            consenting = tuple(map(self.get_tt_value, action['consenting']))
            player_action = self.PC in consenting
            system_action = not self.PC in consenting or len(consenting) > 1
            self._actions.append(TT_action(*map(action.__getitem__, ['id', 'name', 'description']),
                sig, precondition, effect, visibility, consenting, player_action, system_action))
        self._endings = []
        for i, ending in enumerate(json_data['endings']):
            precondition = self.process_tt_condition(json_data['ending_conditions'][i], outer=True)
            self._endings.append(TT_ending(*map(ending.__getitem__, ['id', 'name', 'description']), sig, precondition))
        characters = set().union(*(set(action.consenting) for action in self._actions))
        self._characters = sorted(list(characters), key=lambda entity: entity.index)
    def get_tt_value(self, entry):
        if entry['type'] == 'Constant':
            return self.NULL if entry.get('value', None) is None else (self.TRUE if entry['value'] else self.FALSE)
        elif entry['type'] == 'Entity':
            return self._entities[entry['id']]
        else:
            raise TypeError(f'invalid type: {entry["type"]}')
    def get_tt_signature(self, entry):
        return TT_signature(entry['name'], tuple(map(self.get_tt_value, entry['arguments'])))
    def get_tt_fact(self, variable, value, throw=False):
        flag = ('fact', variable, value)
        domain = self._domains[variable.domain_id]
        if value not in domain.values:
            if throw:
                raise RuntimeError(f'{value} is not in the domain of {variable}, so no fact exists')
            flag = (value, variable)
            if flag not in self._say_once:
                logging.info(f'{value} is not in the domain of {variable}, so no fact exists')
                self._say_once.add(flag)
            return None
        internal_id = domain.values.index(value)
        fact = domain.get_fact(value)
        return fact
    def process_tt_condition(self, entry, outer=False):
        if outer:
            condition = self.process_tt_condition(entry)
            if isinstance(condition, TT_value):
                if condition == self.TRUE:
                    condition = Conjunction()
                elif condition == self.FALSE:
                    condition = Disjunction()
                else:
                    raise RuntimeError(f'unexpected value: {condition}')
            return condition
        if entry is None: entry = {'type': 'Constant', 'value': True}
        if entry['type'] in {'Constant', 'Entity'}:
            return self.get_tt_value(entry)
        elif entry['type'] == 'Variable':
            return self._variables[entry['id']]
        elif entry['type'] == 'Proposition' and entry['operator'] == 'EQUALS':
            if len(entry['arguments']) != 2: raise TypeError(f'invalid number of arguments to EQUALS: {len(entry["arguments"])}')
            lhs, rhs = tuple((self.process_tt_condition(a) for a in  entry['arguments']))
            if isinstance(lhs, TT_value) and isinstance(rhs, TT_value):
                return self.TRUE if lhs == rhs else self.FALSE
            elif isinstance(lhs, TT_value) and isinstance(rhs, TT_variable):
                fact = self.get_tt_fact(rhs, lhs)
                return self.FALSE if fact is None else TT_equality(rhs, fact)
            elif isinstance(lhs, TT_variable) and isinstance(rhs, TT_value):
                fact = self.get_tt_fact(lhs, rhs)
                return self.FALSE if fact is None else TT_equality(lhs, fact)
            else: # both TT_variable
                if lhs.index > rhs.index: lhs, rhs = rhs, lhs
                return self.TRUE if lhs == rhs else TT_equality(lhs, rhs)
        elif entry['type'] == 'Proposition' and entry['operator'] in {'AND', 'OR'}:
            processed = tuple((self.process_tt_condition(a) for a in  entry['arguments']))
            parts = []
            for arg in processed:
                if isinstance(arg, TT_variable):
                    fact = self.get_tt_fact(arg, self.TRUE, throw=True)
                    parts.append(TT_equality(arg, fact))
                elif isinstance(arg, TT_value):
                    if arg == self.FALSE:
                        if entry['operator'] == 'AND': return Disjunction()
                    elif arg == self.TRUE:
                        if entry['operator'] == 'OR': return Conjunction()
                    else:
                        raise RuntimeError(f'no way to handle {arg}')
                elif entry['operator'] == 'AND' and isinstance(arg, Conjunction):
                    parts.extend(arg.args)
                elif entry['operator'] == 'OR' and isinstance(arg, Disjunction):
                    parts.extend(arg.args)
                else:
                    parts.append(arg)
            if len(parts) == 1:
                return parts[0]
            elif entry['operator'] == 'AND':
                return Conjunction(tuple(parts))
            else:
                return Disjunction(tuple(parts))
        elif entry['type'] == 'Proposition' and entry['operator'] == 'NOT':
            if len(entry['arguments']) != 1: raise TypeError(f'invalid number of arguments to NOT: {len(entry["arguments"])}')
            arg = self.process_tt_condition(entry['arguments'][0])
            if isinstance(arg, TT_value):
                return self.FALSE if arg.value else self.TRUE
            elif isinstance(arg, Disjunction) and len(arg.args) == 0:
                return Conjunction()
            elif isinstance(arg, TT_variable):
                fact = self.get_tt_fact(arg, self.TRUE, throw=True)
                return Negation(TT_equality(arg, fact))
            else:
                return Negation(arg)
        elif entry['type'] == 'Proposition':
            raise NotImplementedError(f'unrecognized condition operator: {entry["operator"]}')
        else:
            raise NotImplementedError(f'unrecognized condition type: {entry["type"]}')
    def process_tt_effect(self, entry):
        if entry is None: entry = []
        unconditional = []
        conditional = []
        requirements = []
        for i, part in enumerate(entry):
            variable = self._variables[part['variable']['id']]
            value = self.get_tt_value(part['value'])
            fact = self.get_tt_fact(variable, value, throw=True)
            condition = self.process_tt_condition(part.get('condition', {'type': 'Proposition', 'operator': 'AND', 'arguments': []}), outer=True)
            if isinstance(condition, Conjunction) and len(condition.args) == 0:
                unconditional.append((variable, fact))
            else:
                conditional.append(TT_simple_effect((variable,), (fact,)))
                requirements.append(condition)
        always = TT_simple_effect(*zip(*unconditional)) if unconditional else TT_simple_effect((), ())
        return TT_effect(always, tuple(conditional), tuple(requirements))
    def get_value(self, name):
        for value in self._values:
            if value.name == name: return value
        raise KeyError(f'{self.name} has no value named {name}')
    def get_variable(self, name):
        for variable in self._variables:
            if variable.name == name: return variable
        raise KeyError(f'{self.name} has no variable named {name}')
    def get_ending(self, name):
        for ending in self._endings:
            if ending.name == name: return ending
        raise KeyError(f'{self.name} has no ending named {name}')
    def get_equality(self, lhs, rhs):
        if not isinstance(lhs, (TT_variable, TT_value)):
            raise ValueError(f'{lhs} is not a TT_variable or TT_value')
        if not isinstance(rhs, (TT_variable, TT_value)):
            raise ValueError(f'{rhs} is not a TT_variable or TT_value')
        if isinstance(lhs, TT_value) and isinstance(rhs, TT_value):
            return self.TRUE if lhs == rhs else self.FALSE
        elif isinstance(lhs, TT_value) and isinstance(rhs, TT_variable):
            fact = self.get_tt_fact(rhs, lhs)
            return self.FALSE if fact is None else TT_equality(rhs, fact)
        elif isinstance(lhs, TT_variable) and isinstance(rhs, TT_value):
            fact = self.get_tt_fact(lhs, rhs)
            return self.FALSE if fact is None else TT_equality(lhs, fact)
        else: # both TT_variable
            if lhs.index > rhs.index: lhs, rhs = rhs, lhs
            return self.TRUE if lhs == rhs else TT_equality(lhs, rhs)
    def get_character(self, name):
        for character in self._characters:
            if character.name == name: return character
        raise KeyError(f'{self.name} has no character named {name}')
    def get_tt_action(self, index):
        return self._actions[index]
    def get_tt_ending(self, index):
        return self._endings[index]
    def get_tt_actions_in(self, state):
        return tuple([act for act in self._actions if act.precondition.evaluate_in(state)])
    def get_tt_endings_in(self, state):
        return tuple([end for end in self._endings if end.precondition.evaluate_in(state)])
    def get_events_in(self, state):
        endings = self.get_tt_endings_in(state)
        actions = tuple() if endings else self.get_tt_actions_in(state)
        return actions, endings
    def _init_diff(self, world_state, offset=0):
        # Used for identifying states in a way that is often more compact
        # Currently used for avoiding duplicate state insertions in the story graph
        return frozenset(((var.index + offset, world_state.facts[var.index].value) for var in self._variables if world_state.facts[var.index].value != var.initial))
    def get_init_diff(self, story_state):
        world_diff = self._init_diff(story_state.world_state)
        visible_diff = self._init_diff(story_state.visible_state, len(self._variables))
        return world_diff | visible_diff
    def get_initial(self):
        return TT_StoryState(self, self._initial, self._initial)
    def get_state_after(self, story_state, action):
        # Encapsulates all the logic for applying an action to a state of the story
        world_before = story_state.world_state
        visible_before = story_state.visible_state
        base_change = action.effect.evaluate_in(world_before)
        action_visible = action.visibility.evaluate_in(world_before)

        world_after = world_before.state_after(base_change)
        visible_change = base_change if action_visible else TT_simple_effect((), ())

        # In addition to the directly visible change, the player also discovers the values of any variable
        #    that is visible in the updated world state (world_after) and different from the last-seen value
        update_vars = []
        update_facts = []
        for var, visibility in zip(self._variables, self._var_visibility):
            if var not in visible_change.variables and visibility.evaluate_in(world_after) and visible_before.facts[var.index] != world_after.facts[var.index]:
                update_vars.append(var)
                update_facts.append(world_after.facts[var.index])
        discovered_change = TT_simple_effect(tuple(update_vars), tuple(update_facts))
        visible_after = visible_before.state_after(visible_change).state_after(discovered_change)
        new_story_state = TT_StoryState(self, world_after, visible_after)
        story_update = TT_StoryUpdate(self, action, action_visible, visible_change, discovered_change)
        return new_story_state, story_update
    def get_story(self, actions=[]):
        base = TT_StorySequence(self, [self.get_initial()], [], [])
        for action in actions:
            self.update_story(base, action)
        return base
    def get_next_events(self, story):
        actions, endings = self.get_events_in(story.story_states[-1].world_state)
        return actions, endings
    def update_story(self, story, action, _checked=False):
        # Note: most objects in this file are implemented to be immutable, but the components of the story structure are not
        if _checked:
            story.events.append(action)
            new_story_state, story_update = self.get_state_after(story.story_states[-1], story.events[-1])
            story.story_states.append(new_story_state)
            story.updates.append(story_update)
            actions, endings = self.get_next_events(story)
            if endings:
                story.events.append(endings[0])
        else:
            actions, endings = self.get_next_events(story)
            if action not in actions:
                raise ValueError(f'{str(action)} is not valid in {story}')
            elif story.events and isinstance(story.events[-1], TT_ending):
                raise ValueError(f'{story} has concluded and cannot be updated')
            elif story.events and story.events[-1] is None:
                raise ValueError(f'{story} has halted and cannot be updated')
            self.update_story(story, action, _checked=True)
    # The methods below are primarily for testing uses
    def get_random_story(self, max_length=20):
        story = self.get_story()
        actions, endings = self.get_next_events(story)
        while actions and len(story.events) < max_length:
            action = choice(actions)
            self.update_story(story, action)
            actions, endings = self.get_next_events(story)
        return story
    def __str__(self):
        return f'<TandemTales world "{self.name}" with {len(self._characters)} characters, {len(self._variables)} variables, {len(self._actions)} actions, {len(self._endings)} endings>'
    def get_detailed_string(self):
        indent = ' ' * 4
        lines = [f'TandemTales world "{self.name}":']
        lines.append(f'{indent}entities:')
        for entity in self._entities:
            extra = ''
            if entity in self._characters:
                extra = ' (npc)' if entity.index != 0 else ' (player)'
            lines.append(f'{indent*2}{entity}{extra}')
        lines.append('')
        lines.append(f'{indent}variables:')
        for variable in self._variables:
            lines.append(f'{indent*2}{variable}: initial={variable.initial}')
        lines.append('')
        lines.append(f'{indent}actions:')
        for action in self._actions:
            lines.append(f'{indent*2}{action}')
        lines.append('')
        lines.append(f'{indent}endings:')
        for ending in self._endings:
            lines.append(f'{indent*2}{ending}')
        return '\n'.join(lines)

def load_world_model(path):
    if isinstance(path, str): path = Path(path)
    with path.open('r') as fp:
        json_data = json.load(fp)
    return WorldModel.from_json(json_data)