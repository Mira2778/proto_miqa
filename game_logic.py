# This file provides representations for handling the shared storytelling game mechanics of Tandem Tales.
# 
# This is primarily orchestrated through the GameModel, via GameModel.reset and GameModel.commit_turn,
#    and an associated pair of GameViews which manage each participant's access to the appropriate TT_turn
#    objects.
#
# The logic for managing visibility updates and what, specifically, the player sees is incomplete.
from dataclasses import dataclass
from operator import attrgetter
from world_logic import TT_simple_effect, TT_ending

@dataclass
class TT_turn:
    role : str # GAME_MASTER or PLAYER
    kind : str # PASS, PROPOSE, SUCCEED, or FAIL
    action : int|None # None if PASS, otherwise stores the relevant action index
    replying : bool = False # used to distinguish between the REPLY and OFFER game states
    def __str__(self):
        return f'TT_turn({self.role}, {self.kind}, {self.action})'
    def get_context(self):
        result = {'ROLE': self.role, 'TURN_TYPE': self.kind}
        if not self.action is None:
            result.update(self.action.get_context())
        return result
    def is_pass(self):
        return self.kind == 'PASS'

class GameView:
    def __init__(self, game):
        self.game = game
        self.role = None
        self.reset()
    def reset(self):
        self.described_index = 0
    def can_choose(self):
        return self.game.running() and self.game.active_role == self.role
    def get_turn_objects(self):
        turn_codes = self.get_turn_codes()
        return list(map(self.game.get_choice_from_id, turn_codes))
    def get_choice(self, choice_id):
        return self.game.get_choice_from_id(choice_id)
    def is_replying(self):
        return self.can_choose() and self.game.mode == 'REPLY'
    def describe_turns(self):
        undescribed_turns = []
        while self.described_index < len(self.game.turns):
            turn_entry = self.game.turns[self.described_index]
            described = self.game._world.describer.get_sentence(turn_entry, self.role)
            if not self.game.turn_was_visible[self.described_index]:
                described = f'({described})'
            # Player visibility updates
            changes = []
            discovery = self.game.discoveries[self.described_index]
            for assignment in discovery.parts:
                changes.append(self.game._world.describer.get_sentence(assignment, self.role))
            extra = ' '.join(changes)
            if extra and self.role == self.game._PLAYER:
                described += ' ' + extra
            elif extra and self.role == self.game._SYSTEM:
                described += f' (PLAYER SEES: {extra})'
            undescribed_turns.append(described)
            self.described_index += 1
        return undescribed_turns
    def describe_ending(self):
        if self.game.running():
            return None
        elif self.game.ending is None:
            return 'The story has concluded without a valid ending.'
        else:
            return self.game._world.describer.get_sentence(self.game.ending, self.role)
    def display_turns(self, indent=''):
        for described in self.describe_turns():
            print(f'{indent}{described}')

# Turns are numerically encoded such that:
#    SUCCESS offers/replies are indicated by the index of the action being offered/accepted)
#    FAIL offers/replies are indicated by N_ACTIONS + the offered/refused action index
#    PASS turns are indicated by 2 * N_ACTIONS
class SystemView(GameView):
    def __init__(self, game):
        super().__init__(game)
        self.role = self.game._SYSTEM
    def get_turn_codes(self):
        if not self.can_choose(): return []
        if not self.game.offer is None:
            return list(range(self.game.offer.index, self.game.PASS_ID, self.game.N_ACTIONS))
        choice_ids = []
        actions, endings = self.game._world.get_next_events(self.game.story)
        for action in actions:
            if action.system_action:
                choice_ids.append(action.index)
                if not action.player_action:
                    choice_ids.append(action.index + self.game.N_ACTIONS)
        choice_ids.append(self.game.PASS_ID)
        return choice_ids

# Note: this needs to be updated to enforce visibility limitations (probably in get_turn_codes).
class PlayerView(GameView):
    def __init__(self, game):
        super().__init__(game)
        self.role = self.game._PLAYER
    def get_turn_codes(self):
        if not self.can_choose(): return []
        if not self.game.offer is None:
            return list(range(self.game.offer.index, self.game.PASS_ID, self.game.N_ACTIONS))
        choice_ids = []
        actions, endings = self.game._world.get_next_events(self.game.story)
        for action in actions:
            if action.player_action:
                choice_ids.append(action.index)
        choice_ids.append(self.game.PASS_ID)
        return choice_ids

class GameModel:
    def __init__(self, world):
        self._world = world
        self._SYSTEM = 'GAME_MASTER'
        self._PLAYER = 'PLAYER'
        self.N_ACTIONS = len(self._world._actions)
        self.PASS_ID = 2*self.N_ACTIONS
        self.system_view = SystemView(self)
        self.player_view = PlayerView(self)
        self.views = {self._SYSTEM: self.system_view, self._PLAYER: self.player_view}
        self.reset()
    def reset(self, player_first=False):
        self.story = self._world.get_story()
        self.turns = []
        self.turn_was_visible = []
        self.discoveries = []
        self.active_role = self._SYSTEM
        if player_first:
            self.commit_turn(self.PASS_ID)
        for view in self.views.values(): view.reset()
    def running(self):
        return not self.story.terminated()
    @property
    def ending(self):
        if self.story.events and isinstance(self.story.events[-1], TT_ending):
            return self.story.events[-1]
    @property
    def mode(self):
        if self.turns and self.turns[-1].kind == 'PROPOSE':
            return 'REPLY'
        else:
            return 'OFFER'
    @property
    def offer(self):
        if self.mode == 'REPLY':
            return self.turns[-1].action
    def get_choice_from_id(self, choice_id, role=None, replying=None):
        if role is None: role = self.active_role
        if replying is None: replying = self.mode == 'REPLY'
        if choice_id == self.PASS_ID: return TT_turn(role, 'PASS', None)
        action_index = choice_id - (0 if choice_id < self.N_ACTIONS else self.N_ACTIONS)
        action = self._world.get_tt_action(action_index)
        if choice_id >= self.N_ACTIONS:
            kind = 'FAIL'
        elif replying or role == self._SYSTEM and not action.player_action:
            kind = 'SUCCEED'
        else:
            kind = 'PROPOSE'
        return TT_turn(role, kind, action, replying)
    def commit_turn(self, turn):
        if not self.running(): raise RuntimeError(f'game over, cannot take turns')
        if isinstance(turn, int): turn = self.get_choice_from_id(turn)
        self.turns.append(turn)
        if turn.kind in {'PASS', 'PROPOSE'}: # swap active role
            if self.active_role == self._SYSTEM:
                self.active_role = self._PLAYER
            else:
                self.active_role = self._SYSTEM
        else: # always return to GM control
            self.active_role = self._SYSTEM
        if turn.kind == 'SUCCEED': # update world state and report event as appropriate
            self._world.update_story(self.story, turn.action)
            last_update = self.story.updates[-1]
            was_visible = last_update.was_visible
            act_change = last_update.visible_change
            discovery = last_update.discovered_change
        elif turn.kind == 'FAIL': # report event if appropriate, but don't update state
            was_visible = turn.action.visibility.evaluate_in(self.story.story_states[-1].world_state)
            discovery = TT_simple_effect((), ())
        else: # pass/propose turn, so do nothing but report it
            was_visible = True
            discovery = TT_simple_effect((), ())
        self.turn_was_visible.append(was_visible)
        self.discoveries.append(discovery)
