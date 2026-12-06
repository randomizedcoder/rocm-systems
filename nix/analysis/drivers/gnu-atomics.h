/* gcc accepts C11 atomic_* calls on plain (non-_Atomic) objects and clang does
 * not. borrir-check.py force-includes this header for the TUs clang rejects for
 * that reason: it maps the generic calls to the GNU builtins, which take plain
 * objects. Only for analysis; it also needs every object in the TU to be plain. */
#include <stdatomic.h>

#undef atomic_load
#undef atomic_store
#undef atomic_exchange
#undef atomic_fetch_add
#undef atomic_fetch_sub
#define atomic_load(p) __atomic_load_n((p), __ATOMIC_SEQ_CST)
#define atomic_store(p, v) __atomic_store_n((p), (v), __ATOMIC_SEQ_CST)
#define atomic_exchange(p, v) __atomic_exchange_n((p), (v), __ATOMIC_SEQ_CST)
#define atomic_fetch_add(p, v) __atomic_fetch_add((p), (v), __ATOMIC_SEQ_CST)
#define atomic_fetch_sub(p, v) __atomic_fetch_sub((p), (v), __ATOMIC_SEQ_CST)
