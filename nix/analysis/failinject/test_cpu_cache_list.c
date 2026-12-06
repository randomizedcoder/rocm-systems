/* topology_get_cpu_cache_props() when a calloc in
 * topology_create_temp_cpu_cache_list() fails.
 *
 * Builds the real topology.c against a fake sysfs tree (FI_SYSFS_ROOT) with
 * three CPUs, one cache each. calloc #1 is the CPU list, #2-#4 are the
 * per-CPU cache_prop arrays, #5 is the caller's tbl->cache.
 */
#define _GNU_SOURCE
#include <assert.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "failinject.h"

static char fi_path_buf[4096];
static const char *fi_reroot(const char *path)
{
	const char *root = getenv("FI_SYSFS_ROOT");
	if (root && !strncmp(path, "/sys/", 5)) {
		snprintf(fi_path_buf, sizeof(fi_path_buf), "%s%s", root, path);
		return fi_path_buf;
	}
	return path;
}
static DIR *fi_opendir(const char *p) { return (opendir)(fi_reroot(p)); }
static FILE *fi_fopen(const char *p, const char *m) { return (fopen)(fi_reroot(p), m); }
#define opendir fi_opendir
#define fopen fi_fopen

#include "topology.c"

struct row {
	const char *description;
	int fail_calloc_at;
	int expected_ret;
	int expected_num_caches;
};

static void run_row(const void *r, struct fi_outcome *out)
{
	const struct row *row = r;
	static struct proc_cpuinfo cpuinfo[64];
	node_props_t tbl;

	memset(&tbl, 0, sizeof(tbl));
	fi_fail_calloc_at = row->fail_calloc_at;
	out->ret = topology_get_cpu_cache_props(0, cpuinfo, &tbl);
	out->extra = tbl.node.NumCaches;
	fi_release(tbl.cache);
	out->leaked = fi_live_count();
}

int main(void)
{
	static const struct row rows[] = {
		{ "no failure: three CPUs, one cache each",          0, HSAKMT_STATUS_SUCCESS, 3 },
		{ "CPU list calloc fails",                           1, HSAKMT_STATUS_SUCCESS, 0 },
		{ "first cache_prop calloc fails",                   2, HSAKMT_STATUS_SUCCESS, 0 },
		{ "second cache_prop calloc fails, one CPU read",    3, HSAKMT_STATUS_SUCCESS, 0 },
		{ "last cache_prop calloc fails, two CPUs read",     4, HSAKMT_STATUS_SUCCESS, 0 },
		{ "caller's tbl->cache calloc fails",                5, HSAKMT_STATUS_NO_MEMORY, 3 },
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
			 o.extra == rows[i].expected_num_caches && o.leaked == 0;
		printf("%s  %s: ret %d (want %d), NumCaches %d (want %d), leaked %d\n",
		       ok ? "PASS" : "FAIL", rows[i].description, o.ret,
		       rows[i].expected_ret, o.extra, rows[i].expected_num_caches, o.leaked);
		failed += !ok;
	}
	return failed != 0;
}
