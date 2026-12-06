/* hsakmt_fmm_init_process_apertures() when the per-node loop fails,
 * before and after a GPU has been initialized.
 *
 * Builds the real fmm.c. Topology has three nodes: node 0 is a CPU, nodes 1
 * and 2 are GPUs. calloc #1 is gpu_mem, #2 and #3 are the usable peer arrays
 * of nodes 1 and 2. When the loop completes, the sysfs node count stub
 * returns 0, so the function fails at the next check; that row is the
 * control for "everything was published before the error path".
 */
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>
#include "failinject.h"

#include "fmm.c"
#include "kfdcontext.h"

/* Globals the reached code reads; defined in other libhsakmt TUs. */
bool hsakmt_use_model;
bool hsakmt_is_dgpu;
int hsakmt_debug_level;
int hsakmt_page_size = 4096;
int hsakmt_page_shift = 12;
HsaVersionInfo hsakmt_kfd_version_info;

static int fail_topology_node = -1;
static int fail_drm_node = -1;

#define NUM_NODES 3

HSAKMT_STATUS hsakmt_topology_get_node_props(HsaKFDContext *ctx, HSAuint32 node,
					     HsaNodeProperties *props)
{
	(void)ctx;
	if ((int)node == fail_topology_node)
		return HSAKMT_STATUS_ERROR;
	memset(props, 0, sizeof(*props));
	if (node > 0) {
		props->KFDGpuID = 0x1000 + node;
		props->DrmRenderMinor = 128 + node;
	}
	return HSAKMT_STATUS_SUCCESS;
}

void hsakmt_topology_setup_is_dgpu_param(HsaNodeProperties *props) { (void)props; }

/* Below hsakmt_open_drm_render_device(), which is real. The secondary-context
 * device init it then tries fails without libdrm, which it only logs. */
int hsakmt_drm_open_render(int minor)
{
	if (minor - 128 == fail_drm_node) {
		errno = ENOENT;
		return -1;
	}
	return 100 + minor;
}
int (*hsakmt_fn_amdgpu_device_initialize2)(int fd, bool dedup, uint32_t *major,
					    uint32_t *minor, HsaAMDGPUDeviceHandle *handle);

drmVersionPtr drmGetVersion(int fd) { (void)fd; return NULL; }
uint32_t hsakmt_get_num_sysfs_nodes(HsaKFDContext *ctx) { (void)ctx; return 0; }
uint32_t hsakmt_get_gfxv_by_node_id(HsaKFDContext *ctx, HSAuint32 node_id)
{
	(void)ctx; (void)node_id;
	return 0;
}
HSAKMT_STATUS HSAKMTAPI hsaKmtGetXNACKModeCtx(HsaKFDContext *ctx, HSAint32 *enable)
{
	(void)ctx;
	*enable = 1;
	return HSAKMT_STATUS_SUCCESS;
}

struct row {
	const char *description;
	int fail_topology_node;
	int fail_drm_node;
	int fail_calloc_at;
	int expected_ret;
};

static void run_row(const void *r, struct fi_outcome *out)
{
	const struct row *row = r;
	HsaKFDContext *ctx = calloc(1, sizeof(*ctx));

	hsakmt_kfdcontext_init_fmm_context(ctx);
	fi_calloc_calls = 0;
	fail_topology_node = row->fail_topology_node;
	fail_drm_node = row->fail_drm_node;
	fi_fail_calloc_at = row->fail_calloc_at;

	out->ret = hsakmt_fmm_init_process_apertures(ctx, NUM_NODES);
	/* After a failed init nothing may stay published. */
	out->extra = ctx->fmm_context->gpu_mem != NULL ||
		     ctx->fmm_context->gpu_mem_count != 0;

	fi_release(ctx->fmm_context);
	fi_release(ctx);
	out->leaked = fi_live_count();
}

int main(void)
{
	static const struct row rows[] = {
		{ "gpu_mem calloc fails",                               -1, -1, 1, HSAKMT_STATUS_NO_MEMORY },
		{ "topology lookup fails on the CPU node, no GPU yet",   0, -1, 0, HSAKMT_STATUS_ERROR },
		{ "peer array calloc fails on the first GPU",           -1, -1, 2, HSAKMT_STATUS_NO_MEMORY },
		{ "DRM open fails on the first GPU",                    -1,  1, 0, HSAKMT_STATUS_ERROR },
		{ "topology lookup fails after one GPU initialized",     2, -1, 0, HSAKMT_STATUS_ERROR },
		{ "DRM open fails after one GPU initialized",           -1,  2, 0, HSAKMT_STATUS_ERROR },
		{ "peer array calloc fails after one GPU initialized",  -1, -1, 3, HSAKMT_STATUS_NO_MEMORY },
		{ "control: loop completes, later sysfs check fails",   -1, -1, 0, HSAKMT_STATUS_ERROR },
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
		int ok = o.ret == rows[i].expected_ret && !o.extra && o.leaked == 0;
		printf("%s  %s: ret %d (want %d), still published %d, leaked %d\n",
		       ok ? "PASS" : "FAIL", rows[i].description, o.ret,
		       rows[i].expected_ret, o.extra, o.leaked);
		failed += !ok;
	}
	return failed != 0;
}
