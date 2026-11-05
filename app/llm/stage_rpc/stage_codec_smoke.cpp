#include "ggml-rpc-stage-codec.h"
#include <cassert>
#include <cstdio>
#include <random>
int main() {
    using namespace ggml_rpc_stage_codec;
    std::mt19937 rng(42);
    int packed_count=0,raw_count=0;
    for (size_t size: {size_t(0),size_t(8),size_t(65535),size_t(65536),size_t(262144),size_t(1048576),size_t(16777216)}) {
        for (int kind=0;kind<3;++kind) {
            std::vector<uint8_t> input(size),wire,out;
            for (size_t i=0;i<size;++i) input[i]=kind==0 ? 0 : kind==1 ? uint8_t(i%113) : uint8_t(rng());
            if (pack(input,wire)) {
                ++packed_count;assert(unpack(wire,out));assert(out==input);
                auto truncated=wire;truncated.resize(8);assert(!unpack(truncated,out));
                auto oversized=wire;uint64_t bad=limit+1;std::memcpy(oversized.data(),&bad,8);assert(!unpack(oversized,out));
                auto invalid=wire;bad=0;std::memcpy(invalid.data(),&bad,8);assert(!unpack(invalid,out));
                truncated=wire;truncated.resize(wire.size()/2);assert(!unpack(truncated,out));
            } else ++raw_count;
        }
    }
    assert(packed_count>=8 && raw_count>=13);
    std::printf("%d exact round trips; %d raw fallbacks; malformed frames rejected\n",packed_count,raw_count);
}
