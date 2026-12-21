/* hsaKmtOpenSecondaryKFDCtx() error paths: the KFD fd it opens must be
 * closed exactly once, and nothing it allocates may stay live.
 *
 * Builds the real openclose.c. hsakmt_open() hands out a /dev/null fd,
 * hsakmt_ioctl() and hsakmt_kfdcontext_init_context() fail on request, and
 * close() is counted per fd. calloc #1 is the new context.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#include "failinject.h"

static int kfd_fd_given = -1;
static int kfd_fd_closes;
static int fail_open;
static int fail_ioctl_errno;
static int fail_init_context;

static int fi_close(int fd)
{
	if (fd >= 0 && fd == kfd_fd_given)
		kfd_fd_closes++;
	return (close)(fd);
}
#define close fi_close

#include "openclose.c"

/* Globals the reached code reads; defined in other libhsakmt TUs. */
unsigned long hsakmt_kfd_open_count;
pthread_mutex_t hsakmt_mutex = PTHREAD_MUTEX_INITIALIZER;
int hsakmt_debug_level;

int hsakmt_open(const char *path, int flags)
{
	(void)path; (void)flags;
	if (fail_open) {
		errno = ENOENT;
		return -1;
	}
	kfd_fd_given = open("/dev/null", O_RDWR | O_CLOEXEC);
	return kfd_fd_given;
}

int hsakmt_ioctl(int fd, unsigned long request, void *arg)
{
	(void)fd; (void)request; (void)arg;
	if (fail_ioctl_errno) {
		errno = fail_ioctl_errno;
		return -1;
	}
	return 0;
}

int hsakmt_kfdcontext_init_context(int fd, HsaKFDContext *ctx)
{
	(void)fd; (void)ctx;
	return fail_init_context ? -1 : 0;
}

void hsakmt_kfdcontext_clear_context(HsaKFDContext *ctx) { (void)ctx; }

struct row {
	const char *description;
	int fail_open;
	int fail_ioctl_errno;
	int fail_calloc_at;
	int fail_init_context;
	int expected_ret;
	int expected_closes;
};

static void run_row(const void *r, struct fi_outcome *out)
{
	const struct row *row = r;
	HsaKFDContext *ctx = NULL;

	hsakmt_kfd_open_count = 1;
	fail_open = row->fail_open;
	fail_ioctl_errno = row->fail_ioctl_errno;
	fi_fail_calloc_at = row->fail_calloc_at;
	fail_init_context = row->fail_init_context;

	out->ret = hsaKmtOpenSecondaryKFDCtx(&ctx);
	out->extra = kfd_fd_closes;
	if (ctx) {
		(close)(kfd_fd_given);
		fi_release(ctx);
	}
	out->leaked = fi_live_count();
}

int main(void)
{
	static const struct row rows[] = {
		{ "KFD open fails",                       1, 0,      0, 0, HSAKMT_STATUS_KERNEL_IO_CHANNEL_NOT_OPENED, 0 },
		{ "CREATE_PROCESS not supported",         0, ENOTTY, 0, 0, HSAKMT_STATUS_NOT_SUPPORTED, 1 },
		{ "CREATE_PROCESS fails",                 0, EIO,    0, 0, HSAKMT_STATUS_ERROR, 1 },
		{ "context calloc fails",                 0, 0,      1, 0, HSAKMT_STATUS_NO_MEMORY, 1 },
		{ "context init fails",                   0, 0,      0, 1, HSAKMT_STATUS_NO_MEMORY, 1 },
		{ "control: success keeps the fd open",   0, 0,      0, 0, HSAKMT_STATUS_SUCCESS, 0 },
	};
	int failed = 0;

	for (size_t i = 0; i < sizeof(rows) / sizeof(rows[0]); i++) {
		struct fi_outcome o;
		int sig = 0;
		if (fi_run_isolated(run_row, &rows[i], &o, &sig)) {
			printf("FAIL  %s: crashed (signal or 128+exit %d)\n", rows[i].description, sig);
			failed++;
			continue;
		}
		int ok = o.ret == rows[i].expected_ret &&
			 o.extra == rows[i].expected_closes && o.leaked == 0;
		printf("%s  %s: ret %d (want %d), fd closed %d times (want %d), leaked %d\n",
		       ok ? "PASS" : "FAIL", rows[i].description, o.ret,
		       rows[i].expected_ret, o.extra, rows[i].expected_closes, o.leaked);
		failed += !ok;
	}
	return failed != 0;
}
