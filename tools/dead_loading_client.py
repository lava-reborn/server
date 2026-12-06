"""Allow the dead client's initial read-only load to complete normally.

Master.lenter enters DEAD_STATE before requestInfo. The native dead filter
allows only resurrection, so firstRequest/firstLoad consume their one attempt
without sending equipment or attributes. Keep all mutations filtered out.
"""
from avm_codegen import Compiler


SOURCE = '''
def __deadLoadingFilter():
    this.__deadLoadingFilterOrig()
    reads = ["getInfo", "rp_get_info", "ss_get", "ss_get_si", "ss_get_di", "ss_get_s_si", "e_get_si", "e_get_di", "q_list", "q_si", "q_di", "q_status", "gg_info"]
    i = 0
    while i < len(reads):
        this.deadFilter.setFlag(reads[i], True)
        i = i + 1
'''


def patches(Asm, undef):
    (_name, params, body), = Compiler(Asm, undef).functions(SOURCE)
    return dict(wraps=((('server', 'filters', 'FilterManager'), 'createDSFilter',
                        '__deadLoadingFilterOrig', params, body),))
