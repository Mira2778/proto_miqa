import logging
import errno, os # for errno, strerror
import sys # for stderr, stdout
from argparse import ArgumentParser
from pathlib import Path
from dataclasses import dataclass, field
from queue import PriorityQueue
from world_logic import load_world_model, TT_ending, TT_action, TT_StorySequence, Conjunction, Disjunction, TT_signature
from game_logic import GameModel
from story_graph import TT_StoryGraph, TT_ExplainedStory, TT_goal

# A lower priority number will be expanded sooner.
# As it stands, the approach attempted below was not a useful approach, but demonstrates the use of some of the related functions.
# It is important to note that there are MANY more variations on explanations than variations on the actual
#    sequence of story progress, and it is easy to get stuck iterating through many different possible explanations
#    rather than pushing the story itself forward.
def get_story_priority(story):
    DEFAULT_SCORE = 0
    MISSING_EXPL = 1
    GOOD_EXPL_SCORE = -1
    BEST_EXPL_SCORE = -2
    FINISHED_STORY_SCORE = -5
    EXPANDING_STORY_SCORE = -2
    author_scores = [DEFAULT_SCORE] * (len(story.edge_indexes) + 1)
    character_scores = [[DEFAULT_SCORE] * (len(story.edge_indexes) + 1) for c in story.graph.characters]
    for step_index, edge_index in enumerate(story.edge_indexes):
        state_index, next_index, update = story.graph.get_edge(edge_index)
        for c in update.action.consenting:
            character_scores[c.index][step_index] = MISSING_EXPL # persists if no explanation is provided
        explanation_index = story.explanation_indexes[step_index]
        for explanation in story.graph._explanations[explanation_index].explanations:
            new_expl, action_mask = story.graph.get_justified(state_index, explanation, return_mask=True)
            justified_count = sum(map(int, action_mask))
            justified_fraction = (justified_count / len(action_mask))
            if isinstance(explanation.target, TT_action):
                char_score = GOOD_EXPL_SCORE * justified_fraction
            elif isinstance(explanation.target, TT_goal):
                char_score = BEST_EXPL_SCORE * justified_fraction
            else:
                continue
            character_scores[explanation.character.index][step_index] = char_score
    last_index = story.state_indexes[-1]
    if story.graph.get_endings(last_index):
        author_scores[len(story.edge_indexes)] = FINISHED_STORY_SCORE
    else:
        unique_state_count = len(set(story.state_indexes))
        unique_fraction = (unique_state_count / len(story.state_indexes))
        author_scores[len(story.edge_indexes)] = EXPANDING_STORY_SCORE * unique_fraction
    author_average = sum(author_scores) / len(author_scores)
    character_averages = [sum(character_scores[c.index]) / len(author_scores) for c in story.graph.characters]
    character_average = sum(character_averages) / len(character_averages)
    return (author_average * 10 + character_average)

class SearchProcess:
    def __init__(self, story_graph):
        self._graph = story_graph
        self._instances = []
        self._reverse_index = {}
        self._queue = PriorityQueue()
        self.insert_story(TT_ExplainedStory(self._graph))
    def insert_story(self, explained_story):
        if explained_story not in self._reverse_index:
            self._reverse_index[explained_story] = len(self._instances)
            self._instances.append(explained_story)
            index = self._reverse_index[explained_story]
            score = get_story_priority(explained_story)
            self._queue.put((score, index))
    def do_step(self, max_story_length=None, max_explanation_length=None):
        # Step the search process forward by expanding the next story in the queue,
        #    and introducing every possible story that adds one action to either
        #    the primary sequence or one of the explanations for that sequence.
        score, index = self._queue.get()
        explained_story = self._instances[index]
        for extended_story in explained_story.get_story_extensions(max_length=max_story_length):
            self.insert_story(extended_story)
        for extended_expl in explained_story.get_explanation_extensions(max_length=max_explanation_length):
            self.insert_story(extended_expl)
        return explained_story
    @property
    def story_count(self):
        return len(self._instances)
    @property
    def queue_size(self):
        return self._queue.qsize() # this value is approximate
    def __str__(self):
        return f'Search has found {self.story_count} stories, with ~{self.queue_size} in queue'

# The planning process has not yet been integrated with the interactive aspects of TandemTales.
# The basic structure of the game loop is presented here as an example to build off of.
def test_game(world_model):
    from random import choice
    game = GameModel(world_model)
    game.reset(player_first=False)
    system_view = game.views[game._SYSTEM]
    player_view = game.views[game._PLAYER]
    while game.running():
        view = system_view if system_view.can_choose() else player_view
        selected_choice = choice(view.get_turn_objects())
        game.commit_turn(selected_choice)
    turns = system_view.describe_turns() + [system_view.describe_ending()]
    print('\n'.join(turns))

# Since the TandemTales JSON representation has no goal representation, this is used to introduce hardcoded goals for now.
def get_character_goals(world):
    goals = {}
    if world.name == 'tutorial':
        goals[world.get_character('Player')] = world.get_ending('bought(Coffee)').precondition
        goals[world.get_character('Barista')] = world.get_ending('bought(Coffee)').precondition
    elif world.name == 'crown':
        # (left(Adventurer) == Coin | right(Adventurer) == Coin) | monarch() == Adventurer)
        left_adv_coin = world.get_equality(world.get_variable('left(Adventurer)'), world.get_value('Coin'))
        right_adv_coin = world.get_equality(world.get_variable('right(Adventurer)'), world.get_value('Coin'))
        adventurer_goal = Disjunction((left_adv_coin, right_adv_coin, world.get_ending('becameMonarch(Adventurer)').precondition))
        goals[world.get_character('Adventurer')] = adventurer_goal
        # left(Alchemist) == Coin & right(Alchemist) == Coin & criminal(Alchemist) == false
        left_alc_coin = world.get_equality(world.get_variable('left(Alchemist)'), world.get_value('Coin'))
        right_alc_coin = world.get_equality(world.get_variable('right(Alchemist)'), world.get_value('Coin'))
        alc_criminal = world.get_equality(world.get_variable('criminal(Alchemist)'), world.get_value('false'))
        alchemist_goal = Conjunction((left_alc_coin, right_alc_coin, alc_criminal))
        goals[world.get_character('Alchemist')] = alchemist_goal
        goals[world.get_character('Bandit')] = world.get_ending('becameMonarch(Bandit)').precondition
        goals[world.get_character('Guard')] = world.get_ending('becameMonarch(Heir)').precondition
        goals[world.get_character('Heir')] = world.get_ending('becameMonarch(Heir)').precondition
    else:
        raise NotImplementedError(f'no character goals for {world.name}')
    return [TT_goal(character, TT_signature('goal', (character,)), goal) for character, goal in goals.items()]

if __name__ == '__main__':
    def main(args):
        world_model = load_world_model(args.model_file)
        character_goals = get_character_goals(world_model)
        print('Character goals:')
        for goal in character_goals:
            print(f'    {goal}')
        story_graph = TT_StoryGraph(world_model, character_goals)
        search_process = SearchProcess(story_graph)
        count = 0
        print(search_process)
        while search_process.queue_size > 0:
            explained_story = search_process.do_step(max_story_length=8, max_explanation_length=5)
            if count % 1000 == 0:
                print(search_process)
                print('\t',explained_story.to_story_sequence())
            count += 1
            if count > 5000: break
        return 0

    parser = ArgumentParser(prog='ProtoMIQA',
                        description='')
    parser.add_argument('model_file', help='A JSON file describing the story model that should be used.')
    parser.add_argument('-l', '--loglevel', metavar='LEVEL', choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'], default='WARNING',
        help='The logging verbosity level, selected from DEBUG, INFO, WARNING, ERROR, or CRITICAL.', type=str.upper)
    parser.add_argument('-L', '--log', default='stderr', help='The name of a file or stream to log to.', type=str.lower)
    parser.add_argument('--profile', action='store_true', help='A flag indicating that main should be run with profiling turned on.')

    args = parser.parse_args()

    if args.log in {'stderr', '-', 'stdout'}:
        logging.basicConfig(
            format='[%(asctime)s] (%(levelname)s|%(name)s|%(funcName)s) %(message)s', datefmt='%H:%M:%S',
            level=getattr(logging, args.loglevel.upper()),
            stream=sys.stdout if args.log == 'stdout' else sys.stderr,
        )
    else:
        logging.basicConfig(
            format='[%(asctime)s] (%(levelname)s|%(name)s|%(funcName)s) %(message)s', datefmt='%H:%M:%S',
            level=getattr(logging, args.loglevel.upper()),
            filename=args.log
        )
    if args.profile:
        import cProfile
        profiler = cProfile.Profile()
        profiler.enable()
    logging.info('Program started.')
    result = main(args)
    logging.info('Program completed.')
    if args.profile:
        profiler.disable()
        import pstats, io
        from pstats import SortKey
        stream = io.StringIO()
        statistics = pstats.Stats(profiler, stream=stream).sort_stats(SortKey.CUMULATIVE)
        statistics.print_stats(10)
        statistics = pstats.Stats(profiler, stream=stream).sort_stats(SortKey.TIME)
        statistics.print_stats(10)
        print(stream.getvalue())
        statistics.dump_stats('profile.out')

    exit(result)
