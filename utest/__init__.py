from .basic_tests import BasicCFNStack
from .action_parsing_tests import BasicActionTuple
from .fixes_tests import DeployFixes

SOPTS = {
    "basic": BasicCFNStack,
    "parse": BasicActionTuple,
    "fixes": DeployFixes
}
