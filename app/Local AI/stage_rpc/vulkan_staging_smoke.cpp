// Exercise retained upload staging, two Vulkan contexts, async inputs and reuse.
#include "ggml.h"
#include "ggml-backend.h"
#include "ggml-alloc.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
struct Case {
    ggml_backend_t backend;
    ggml_context * ctx;
    ggml_backend_buffer_t buffer;
    ggml_tensor * a;
    ggml_tensor * b;
    ggml_tensor * out;
    ggml_cgraph * graph;
};
int main() {
    ggml_backend_load_all();
    auto dev=ggml_backend_dev_by_name("Vulkan0");
    assert(dev);
    constexpr int n=24*1024*1024; // 96 MiB per tensor, above the trim threshold.
    constexpr size_t bytes=size_t(n)*sizeof(float);
    Case cases[2];
    for (auto & c:cases) {
        c.backend=ggml_backend_dev_init(dev,nullptr);assert(c.backend);
        c.ctx=ggml_init({4*1024*1024,nullptr,true});assert(c.ctx);
        c.a=ggml_new_tensor_1d(c.ctx,GGML_TYPE_F32,n);
        c.b=ggml_new_tensor_1d(c.ctx,GGML_TYPE_F32,n);
        c.out=ggml_add(c.ctx,c.a,c.b);ggml_set_output(c.out);
        c.graph=ggml_new_graph_custom(c.ctx,2048,false);
        ggml_build_forward_expand(c.graph,c.out);
        c.buffer=ggml_backend_alloc_ctx_tensors(c.ctx,c.backend);assert(c.buffer);
    }
    std::vector<float> a(n),b(n),expected(n),out(n);
    for (int round=0;round<4;++round) {
        for (int i=0;i<n;++i) {
            a[i]=float(i%17+round)*0.25f;
            b[i]=float(i%7+round)*0.125f;
            expected[i]=a[i]+b[i];
        }
        for (int j=0;j<2;++j) {
            auto & c=cases[j];
            if (j==0) {
                ggml_backend_tensor_set(c.a,a.data(),0,bytes);
                ggml_backend_tensor_set(c.b,b.data(),0,bytes);
            } else {
                ggml_backend_tensor_set_async(c.backend,c.a,a.data(),0,bytes);
                ggml_backend_tensor_set_async(c.backend,c.b,b.data(),0,bytes);
            }
            assert(ggml_backend_graph_compute_async(c.backend,c.graph)==GGML_STATUS_SUCCESS);
        }
        for (int j=0;j<2;++j) {
            auto & c=cases[j];ggml_backend_synchronize(c.backend);
            ggml_backend_tensor_get(c.out,out.data(),0,bytes);
            assert(std::memcmp(out.data(),expected.data(),bytes)==0);
            std::printf("round=%d context=%d: %d floats exactly match\n",round,j,n);
        }
    }
    for (auto & c:cases) {
        ggml_backend_buffer_free(c.buffer);ggml_free(c.ctx);ggml_backend_free(c.backend);
    }
}
