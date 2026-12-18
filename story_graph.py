# This file provides a representation of the statespace graph and paths through it, and other tools for
#    planning within it, including TT_goal for representing character goals, and TT_Explanation and
#    TT_JointExplanation for representing the associated character plans.
# It also provides explict representation of story sequences in the graph with TT_StoryPath, and
#    TT_ExplainedStory which augments that representation with explanations for each action along
#    the primary path (but not the explanations themselves).
# An empty TT_JointExplanation is used to represent the lack of an explanation.
import logging
from dataclasses import dataclass, field
from world_logic import WorldModel, TT_value, TT_state, TT_action, TT_StoryState, TT_StorySequence
from random import choice
from itertools import product

@dataclass(frozen=True)
class TT_goal:
    character: TT_value
    signature : TT_signature
    precondition : Proposition
    def __str__(self):
        return f'{self.signature}: {self.precondition}'

@dataclass(frozen=True)
class TT_Explanation:
    graph : TT_StoryGraph = field(compare=False)
    actions : Sequence[TT_action] = tuple()
    target : TT_action|TT_goal|None = None
    character : TT_value|None = None
    def __str__(self):
        seq_str = '[' + ", ".join(map(str, self.actions)) + ']'
        return f'{self.character} wants {seq_str} for {self.target}'

@dataclass(frozen=True)
class TT_JointExplanation:
    graph : TT_StoryGraph = field(compare=False)
    explanations : Sequence[TT_Explanation] = frozenset()
    def split_by_character(self, character):
        in_group = []
        out_group = []
        for expl in self.explanations:
            if expl.character == character:
                in_group.append(expl)
            else:
                out_group.append(expl)
        if len(in_group) > 1:
            raise RuntimeError(f'too many explanations for {character}')
        return in_group[0], out_group

@dataclass(frozen=True)
class TT_StoryPath:
    graph : TT_StoryGraph = field(compare=False)
    state_indexes : Sequence[int] = (0,)
    edge_indexes : Sequence[int] = tuple()
    @property
    def last_index(self):
        return self.state_indexes[-1]
    @property
    def actions(self):
        return tuple([self.graph.get_edge(edge_index)[-1].action for edge_index in self.edge_indexes])
    def get_after(self, edge_index):
        source_id, target_id, update = self.graph._edges[edge_index]
        return TT_StoryPath(self.graph, self.state_indexes + (target_id,), self.edge_indexes + (edge_index,))
    def to_story_sequence(self, terminate=False):
        story_states = [self.graph.get_state(state_id) for state_id in self.state_indexes]
        story_updates = [self.graph.get_edge(edge_index)[-1] for edge_index in self.edge_indexes]
        story_events = [update.action for update in story_updates]
        if self.graph.get_endings(self.state_indexes[-1]):
            story_events.append(self.graph.get_endings(self.state_indexes[-1])[0])
        elif terminate:
            story_events.append(None)
        return TT_StorySequence(self.graph._world, story_states, story_updates, story_events)

@dataclass(frozen=True)
class TT_ExplainedStory(TT_StoryPath):
    explanation_indexes : Sequence[int] = tuple()
    def get_after(self, edge_index, explanation_index=0):
        # Get a new instance extending the primary sequence, defaulting to leaving it unexplained.
        source_id, target_id, update = self.graph.get_edge(edge_index)
        return TT_ExplainedStory(self.graph,
            self.state_indexes + (target_id,),
            self.edge_indexes + (edge_index,),
            self.explanation_indexes + (explanation_index,))
    def with_edge_explanation(self, step_index, explanation_index):
        # Get a new instance changing the explanation for one of the steps in the primary sequence.
        new_explanation_indexes = self.explanation_indexes[:step_index] + (explanation_index,) + self.explanation_indexes[step_index+1:]
        return TT_ExplainedStory(self.graph, self.state_indexes, self.edge_indexes, new_explanation_indexes)
    def get_story_extensions(self, max_length=None):
        # Get every possible extension of the primary sequence (with the new action left unexplained).
        if not max_length is None and len(self.edge_indexes) >= max_length:
            return []
        new_stories = []
        self.graph.expand_if_needed(self.state_indexes[-1])
        for edge_index in self.graph.get_info(self.state_indexes[-1])['out_edges']:
            new_stories.append(self.get_after(edge_index))
        return new_stories
    def get_explanation_extensions(self, step_index=None, max_length=None):
        # Get every possible change of explanation that either provides a one-step explanation for an unexplained action
        #    or else extends the existing explanation by one step.
        new_stories = []
        if step_index is None:
            for step_index in range(len(self.edge_indexes)):
                new_stories += self.get_explanation_extensions(step_index, max_length=max_length)
        else:
            edge_index = self.edge_indexes[step_index]
            explanation_index = self.explanation_indexes[step_index]
            for new_explanation_index in self.graph.get_continuations_for(edge_index, explanation_index, max_length=max_length):
                new_stories.append(self.with_edge_explanation(step_index, new_explanation_index))
        return new_stories

class TT_StoryGraph:
    def __init__(self, world, character_goals):
        self._world = world
        self.characters = self._world._characters
        self.npcs = self._world._characters[1:]
        self._character_goals = character_goals
        self._states = []
        self._state_attributes = []
        self._state_index = {}
        self._edges = []
        self._edge_attributes = []
        self._edge_index = {}
        self._explanations = []
        self._explanation_index = {}
        self.insert_state(self._world.get_initial())
        self.insert_explanation(TT_JointExplanation(self))
    def get_info(self, state_id):
        return self._state_attributes[state_id]
    def get_actions(self, state_id):
        state_info = self.get_info(state_id)
        return [self._world.get_tt_action(act_id) for act_id in state_info['actions']]
    def get_endings(self, state_id):
        state_info = self.get_info(state_id)
        return [self._world.get_tt_ending(end_id) for end_id in state_info['endings']]
    def get_satisfied_goals(self, character, state_id):
        satisfied = []
        for goal in self._character_goals:
            if goal.character == character and goal.precondition.evaluate_in(self._states[state_id].world_state):
                satisfied.append(goal)
        return satisfied
    def get_state(self, state_id):
        return self._states[state_id]
    def get_edge(self, edge_index):
        return self._edges[edge_index]
    def insert_state(self, new_story_state):
        diff = self._world.get_init_diff(new_story_state)
        if diff not in self._state_index:
            self._state_index[diff] = len(self._states)
            self._states.append(new_story_state)
            self._state_attributes.append({
                'expanded': len(new_story_state.endings) > 0,
                'actions': {act.index for act in new_story_state.world_actions},
                'endings': {end.index for end in new_story_state.endings},
                'act_edges': {},
                'out_edges': set()}
            )
        index_here = self._state_index[diff]
        return index_here
    def insert_edge(self, source_id, target_id, story_update):
        action_id = story_update.action.index
        if (source_id, target_id, action_id) not in self._edge_index:
            self._edge_index[(source_id, target_id, action_id)] = len(self._edges)
            self._edges.append((source_id, target_id, story_update))
        edge_index = self._edge_index[(source_id, target_id, action_id)]
        self._state_attributes[source_id]['act_edges'][action_id] = edge_index
        self._state_attributes[source_id]['out_edges'].add(edge_index)
    def insert_explanation(self, new_explanation):
        key = new_explanation#.get_key()
        if key not in self._explanation_index:
            self._explanation_index[key] = len(self._explanations)
            self._explanations.append(new_explanation)
        return self._explanation_index[key]
    def expand_from(self, source_id):
        current_count = len(self._states)
        curr_state = self._states[source_id]
        for action in self.get_actions(source_id):
            next_state, update = self._world.get_state_after(curr_state, action)
            next_id = self.insert_state(next_state)
            self.insert_edge(source_id, next_id, update)
        self._state_attributes[source_id]['expanded'] = True
        return list(range(current_count, len(self._states)))
    def expand_if_needed(self, state_id):
        if not self.get_info(state_id)['expanded']: self.expand_from(state_id)
    def get_path(self, start_id=0, actions=[], action_mask=None):
        # Construct the story path associated with a sequence of actions starting from the given index.
        # Add new edges as needed, and skip actions that are false in action_mask (if provided).
        story_path = TT_StoryPath(self, (start_id,), tuple())
        current_id = story_path.state_indexes[-1]
        for step_index, action in enumerate(actions):
            if action_mask is not None and not action_mask[step_index]:
                continue
            self.expand_if_needed(current_id)
            if action.index in self.get_info(current_id)['act_edges']:
                edge_index = self.get_info(current_id)['act_edges'][action.index]
                story_path = story_path.get_after(edge_index)
                current_id = story_path.state_indexes[-1]
            else:
                return None
        return story_path
    def test_explanation(self, start_id, explanation, action_mask=None):
        # Test if an explanation is valid starting from start_id, which requires that
        #    it can be applied in full and then satisfies the action precondition or goal
        #    given by explanation.target.
        story_path = self.get_path(start_id, explanation.actions, action_mask)
        if story_path is None:
            return False
        if isinstance(explanation.target, TT_action):
            return explanation.target in self.get_actions(story_path.state_indexes[-1])
        elif isinstance(explanation.target, TT_goal):
            return explanation.target in self.get_satisfied_goals(explanation.character, story_path.state_indexes[-1])
        else:
            raise NotImplementedError(f'not implemented for explanation with target {explanation.target}')
    def get_justified(self, start_id, explanation, action_mask=None, return_mask=False):
        # Get a "well-justified" version of an explanation, found by recursively removing any single action
        #    which can be removed without resulting in an invalid explanation (as determined by test_explanation).
        # If no single action can be removed, the explanation itself is well-justified.
        # action_mask is True where an action persists in a well-justified sequence and so can be considered
        #    a well-justified action, and False where an action can be removed.
        if action_mask is None:
            if not self.test_explanation(start_id, explanation, action_mask):
                return None
            action_mask = [True] * len(explanation.actions)
        for i, action in enumerate(explanation.actions):
            if not action_mask[i]: continue
            new_mask = action_mask[:i] + [False] + action_mask[i+1:]
            if self.test_explanation(start_id, explanation, new_mask):
                return self.get_justified(start_id, explanation, new_mask, return_mask)
        new_sequence = [action for i, action in enumerate(explanation.actions) if action_mask[i]]
        if all(action_mask):
            new_explanation = explanation
        else:
            new_explanation = TT_Explanation(self, tuple(new_sequence), explanation.target, explanation.character)
        if return_mask:
            return new_explanation, action_mask
        else:
            return new_explanation
    def get_continuations_for(self, edge_index, explanation_index, select_character=None, max_length=None):
        # Identify new explanations that could apply to this edge, extending the explanation identified by explanation_index.
        # If explanation_index == 0, this is the base non-explanation, which is extended by each 1-step explanation that
        #    uses the action associated with edge_index and is valid otherwise.
        # Otherwise, the JointExplanation is extended by choosing an n-step character explanation (which may be the only explanation)
        #    that uses a target action, and replacing it with an (n+1)-step explanation which uses the target action in the plan
        #    sequence and uses a new (valid) target.
        source_id, target_id, update = self._edges[edge_index]
        expl_action = update.action
        continuations = []
        if explanation_index == 0:
            new_expls_per_character = []
            # get each possible one-step character explanation
            for character in expl_action.consenting:
                new_expls = []
                for target_action in self.get_actions(target_id):
                    new_expls.append(TT_Explanation(self, (expl_action,), target_action, character))
                for target_goal in self.get_satisfied_goals(character, target_id):
                    new_expls.append(TT_Explanation(self, (expl_action,), target_goal, character))
                new_expls_per_character.append(new_expls)
            # combine character explanations if necessary
            for expl_combination in product(*new_expls_per_character):
                continuations.append(self.insert_explanation(TT_JointExplanation(self, frozenset(expl_combination))))
        elif select_character is None and len(expl_action.consenting) > 1:
            for character in expl_action.consenting:
                continuations += self.get_continuations_for(edge_index, explanation_index, character, max_length=max_length)
        elif len(expl_action.consenting) > 1:
            select_expl, remaining = self._explanations[explanation_index].split_by_character(select_character)
            new_select_expls = []
            if isinstance(select_expl.target, TT_action):
                # get extended plan sequence
                new_plan = select_expl.actions + (select_expl.target,)
                if not max_length is None and len(new_plan) > max_length: return []
                last_state_index = self.get_path(source_id, new_plan).state_indexes[-1]
                # get each new possible target
                for target_action in self.get_actions(last_state_index):
                    new_select_expls.append(TT_Explanation(self, new_plan, target_action, select_character))
                for target_goal in self.get_satisfied_goals(select_character, last_state_index):
                    new_select_expls.append(TT_Explanation(self, new_plan, target_goal, select_character))
            for new_expl in new_select_expls:
                expl_combination = (new_expl,) + tuple(remaining)
                continuations.append(self.insert_explanation(TT_JointExplanation(self, frozenset(expl_combination))))
        else:
            select_expl = tuple(self._explanations[explanation_index].explanations)[0]
            select_character = select_expl.character
            new_select_expls = []
            if isinstance(select_expl.target, TT_action):
                # get extended plan sequence
                new_plan = select_expl.actions + (select_expl.target,)
                if not max_length is None and len(new_plan) > max_length: return []
                last_state_index = self.get_path(source_id, new_plan).state_indexes[-1]
                # get each new possible target
                for target_action in self.get_actions(last_state_index):
                    new_select_expls.append(TT_Explanation(self, new_plan, target_action, select_character))
                for target_goal in self.get_satisfied_goals(select_character, last_state_index):
                    new_select_expls.append(TT_Explanation(self, new_plan, target_goal, select_character))
            for new_expl in new_select_expls:
                continuations.append(self.insert_explanation(TT_JointExplanation(self, frozenset({new_expl}))))
        return continuations
    # The functions below are primarily for testing.
    def get_frontier(self):
        to_expand = []
        for index, info in enumerate(self._state_attributes):
            if not info['expanded']: to_expand.append(index)
        return to_expand
    def expand_frontier(self, expand_indexes=None):
        if expand_indexes is None: expand_indexes = self.get_frontier()
        new_indexes = []
        for index in expand_indexes:
            new_indexes += self.expand_from(index)
        return new_indexes
    def get_random_path(self, start_id=0, max_length=20):
        story_path = TT_StoryPath(self, (start_id,), tuple())
        current_id = story_path.state_indexes[-1]
        edge_indexes = list(self.get_info(current_id)['out_edges'])
        while edge_indexes and len(story_path.edge_indexes) < max_length:
            edge_index = choice(edge_indexes)
            story_path = story_path.get_after(edge_index)
            current_id = story_path.state_indexes[-1]
            edge_indexes = list(self.get_info(current_id)['out_edges'])
        return story_path
    def get_random_story(self, start_id=0, max_length=20):
        story_path = self.get_random_path(start_id, max_length)
        return story_path.to_story_sequence(terminate=True)