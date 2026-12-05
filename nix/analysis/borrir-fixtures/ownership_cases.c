#include <stdlib.h>
#include <string.h>
int use_after_free(void) { int *p = malloc(4); if (!p) return 0; free(p); *p = 1; return 0; }
void double_free(void) { int *p = malloc(4); free(p); free(p); }
int *stack_escape(void) { int x = 0; return &x; }
int leak(void) { int *p = malloc(4); if (!p) return 1; *p = 1; return 0; }
void safe(void) { int *p = malloc(4); if (!p) return; *p = 1; free(p); }
struct holder { int *p; };
void handoff(struct holder *h) { int *p = malloc(4); h->p = p; }
size_t strdup_leak(const char *s) { char *d = strdup(s); if (!d) return 0; return strlen(d); }
int realloc_use_old(void) {
	int *p = malloc(4);
	if (!p) return 1;
	int *q = realloc(p, 8);
	if (!q) { free(p); return 1; }
	*p = 1;
	free(q);
	return 0;
}
void maybe_alloc(int want) {
	int *p = want ? malloc(4) : NULL;
	if (p) free(p);
}
struct pair { long a, b; };
struct pair struct_return(long x) { struct pair r = { x, x }; return r; }
void container_freed(void) {
	struct holder *h = malloc(sizeof(*h));
	if (!h) return;
	h->p = malloc(4);
	free(h);
}
struct holder *container_returned(void) {
	struct holder *h = malloc(sizeof(*h));
	if (!h) return NULL;
	h->p = malloc(4);
	return h;
}
void keep(int *p);
void call_handoff(void) { int *p = malloc(4); if (p) keep(p); }
void regrow(int big) {
	char *m = calloc(16, 1);
	if (!m) return;
	if (big) {
		free(m);
		m = calloc(64, 1);
		if (!m) return;
	}
	free(m);
}
