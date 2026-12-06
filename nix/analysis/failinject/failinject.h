/* Failure injection and allocation tracking for libhsakmt error-path tests.
 *
 * Include after the system headers and before the libhsakmt .c file under
 * test. Allocations made by that file are tracked; fi_fail_calloc_at = N
 * makes the Nth calloc return NULL, and fi_zero_calloc_null makes every
 * zero-size calloc return NULL (allowed by C, not done by glibc). Each table row runs in a child process,
 * so a crash fails that row only.
 */
#ifndef FAILINJECT_H
#define FAILINJECT_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>

#define FI_MAX_LIVE 4096
static void *fi_live[FI_MAX_LIVE];
static int fi_calloc_calls;
static int fi_fail_calloc_at; /* 0 = never fail */
static int fi_zero_calloc_null;

static void fi_track(void *p)
{
	for (int i = 0; p && i < FI_MAX_LIVE; i++)
		if (!fi_live[i]) { fi_live[i] = p; return; }
}

static void fi_untrack(void *p)
{
	for (int i = 0; p && i < FI_MAX_LIVE; i++)
		if (fi_live[i] == p) { fi_live[i] = NULL; return; }
}

static int fi_live_count(void)
{
	int n = 0;
	for (int i = 0; i < FI_MAX_LIVE; i++)
		n += fi_live[i] != NULL;
	return n;
}

static void *fi_calloc(size_t n, size_t sz)
{
	if (++fi_calloc_calls == fi_fail_calloc_at)
		return NULL;
	if (fi_zero_calloc_null && (n == 0 || sz == 0))
		return NULL;
	void *p = (calloc)(n, sz);
	fi_track(p);
	return p;
}

static void *fi_malloc(size_t sz)
{
	void *p = (malloc)(sz);
	fi_track(p);
	return p;
}

static void *fi_realloc(void *old, size_t sz)
{
	void *p = (realloc)(old, sz);
	if (p) { fi_untrack(old); fi_track(p); }
	return p;
}

static void fi_free(void *p)
{
	fi_untrack(p);
	(free)(p);
}

/* Free through the tracker from test code (results the caller owns). */
#define fi_release(p) fi_free(p)

#define calloc fi_calloc
#define malloc fi_malloc
#define realloc fi_realloc
#define free fi_free

/* Outcome of one row, written by the child and checked by the parent. */
struct fi_outcome {
	int ret;      /* function result */
	int extra;    /* row-specific value (cache count, gpu_mem_count, ...) */
	int leaked;   /* tracked allocations still live after cleanup */
};

/* Run fn in a child. Returns 0 and fills *out, or -1 with *sig set if the
 * child died. */
static int fi_run_isolated(void (*fn)(const void *row, struct fi_outcome *out),
			   const void *row, struct fi_outcome *out, int *sig)
{
	int pfd[2];
	if (pipe(pfd))
		return -1;
	pid_t pid = fork();
	if (pid == 0) {
		struct fi_outcome o = {0};
		close(pfd[0]);
		fn(row, &o);
		if (write(pfd[1], &o, sizeof(o)) != sizeof(o))
			_exit(2);
		_exit(0);
	}
	close(pfd[1]);
	ssize_t got = read(pfd[0], out, sizeof(*out));
	close(pfd[0]);
	int status = 0;
	waitpid(pid, &status, 0);
	/* Signal number, or 128 + exit status when a sanitizer exits instead. */
	*sig = WIFSIGNALED(status) ? WTERMSIG(status) :
	       WEXITSTATUS(status) ? 128 + WEXITSTATUS(status) : 0;
	return (got == sizeof(*out) && !*sig) ? 0 : -1;
}
#endif
