#include <stdlib.h>
int use_after_free(void) { int *p = malloc(4); if (!p) return 0; free(p); *p = 1; return 0; }
void double_free(void) { int *p = malloc(4); free(p); free(p); }
int *stack_escape(void) { int x = 0; return &x; }
int leak(void) { int *p = malloc(4); if (!p) return 1; *p = 1; return 0; }
void safe(void) { int *p = malloc(4); if (!p) return; *p = 1; free(p); }
struct holder { int *p; };
void handoff(struct holder *h) { int *p = malloc(4); h->p = p; }
