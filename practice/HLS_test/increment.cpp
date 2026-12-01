#include <ap_int.h>
#include <iostream>

ap_uint<2> increment(ap_uint<2> x) {
    #pragma HLS INTERFACE ap_none port=x
    #pragma HLS INTERFACE ap_ctrl_hs port=return
    return x+1;
}

int main() {
    for (int i=0; i<4; i++) {
        ap_uint<2> result = increment(i);
        std::cout << i << "->" << result << std::endl;
        if (result != (i+1) % 4) {
            return 1;
        }
    }
    return 0;
}