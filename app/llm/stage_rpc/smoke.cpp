// Integration check against a stage-enabled RPC server exposing CUDA0,CPU.
// Alternating devices and repeated host inputs exercise ordering, allocator
// reuse, graph reuse, and updated inputs without downloading a model.
#include "ggml.h"
#include "ggml-backend.h"
#include "ggml-cpu.h"
#include "ggml-rpc.h"
#include "ggml-rpc-stage.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

int main(int argc, char ** argv) {
    const char * endpoint = argc > 1 ? argv[1] : "10.42.0.2:50054";
    ggml_backend_t gpu = ggml_backend_rpc_init(endpoint, 0);
    ggml_backend_t remote_cpu = ggml_backend_rpc_init(endpoint, 1);
    ggml_backend_t cpu = ggml_backend_cpu_init();
    assert(gpu && remote_cpu && cpu);
    ggml_backend_t backends[] = {gpu, remote_cpu, cpu};
    auto sched = ggml_backend_sched_new(backends, nullptr, 3, 2048, false, false);
    auto ctx = ggml_init({32*1024*1024, nullptr, true});
    assert(ctx);
    constexpr int width = 16384, layers = 12;
    auto a = ggml_new_tensor_1d(ctx, GGML_TYPE_F32, width);
    auto b = ggml_new_tensor_1d(ctx, GGML_TYPE_F32, width);
    ggml_set_name(a, "host_a"); ggml_set_name(b, "host_b");
    ggml_set_input(a); ggml_set_input(b);
    ggml_backend_sched_set_tensor_backend(sched, a, cpu);
    ggml_backend_sched_set_tensor_backend(sched, b, cpu);
    auto result = a;
    for (int i = 0; i < layers; ++i) {
        result = ggml_add(ctx, result, b);
        ggml_format_name(result, "stage_%d", i);
        ggml_backend_sched_set_tensor_backend(sched, result, i%2 ? remote_cpu : gpu);
    }
    ggml_set_output(result);
    auto graph = ggml_new_graph_custom(ctx, 2048, false);
    ggml_build_forward_expand(graph, result);
    assert(ggml_backend_sched_alloc_graph(sched, graph));
    auto reg = ggml_backend_dev_backend_reg(ggml_backend_get_device(gpu));
    auto stage = (ggml_rpc_stage_v1_t) ggml_backend_reg_get_proc_address(reg, "ggml_rpc_stage_v1");
    assert(stage);
    auto stage_calls = (uint64_t (*)()) ggml_backend_reg_get_proc_address(reg, "ggml_rpc_stage_calls_v1");
    assert(stage_calls);
    ggml_rpc_stage_step_v1 single{gpu, graph, nullptr, 0};
    assert(stage(&single, 1, false) == 0);
    ggml_rpc_stage_step_v1 mixed[] = {single, {cpu, graph, nullptr, 0}};
    assert(stage(mixed, 2, false) == 0);
    std::vector<float> av(width), bv(width), out(width), reference(width);
    for (int round = 0; round < 4; ++round) {
        for (int i = 0; i < width; ++i) {
            av[i] = (i%17 + round)*0.25f;
            bv[i] = (i%7 + round)*0.125f;
            reference[i] = av[i] + layers*bv[i];
        }
        for (int enabled = 0; enabled < 2; ++enabled) {
            if (enabled) setenv("GGML_RPC_STAGE", "1", 1);
            else unsetenv("GGML_RPC_STAGE");
            ggml_backend_tensor_set(a, av.data(), 0, width*sizeof(float));
            ggml_backend_tensor_set(b, bv.data(), 0, width*sizeof(float));
            auto before = stage_calls();
            assert(ggml_backend_sched_graph_compute(sched, graph) == GGML_STATUS_SUCCESS);
            assert(enabled ? stage_calls()>before : stage_calls()==before);
            ggml_backend_tensor_get(result, out.data(), 0, width*sizeof(float));
            assert(std::memcmp(out.data(), reference.data(), width*sizeof(float)) == 0);
            std::printf("round=%d stage=%d: %d floats exactly match\n", round, enabled, width);
        }
    }
    ggml_backend_sched_free(sched);
    ggml_free(ctx);
    for (auto backend : backends) ggml_backend_free(backend);
}
