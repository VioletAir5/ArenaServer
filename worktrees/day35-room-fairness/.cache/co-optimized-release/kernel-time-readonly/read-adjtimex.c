#include <sys/timex.h>
#include <stdio.h>
#include <errno.h>
int main(void) { struct timex tx = {0}; tx.modes = 0; int rc = adjtimex(&tx); printf("{\"read_only_modes\":%u,\"return_code\":%d,\"errno\":%d,\"frequency_scaled_ppm\":%ld,\"frequency_ppm\":%.9f,\"tick_us\":%ld,\"status\":%d,\"offset\":%ld,\"tolerance_scaled_ppm\":%ld,\"maxerror\":%ld,\"esterror\":%ld}\n", tx.modes, rc, errno, tx.freq, (double)tx.freq / 65536.0, tx.tick, tx.status, tx.offset, tx.tolerance, tx.maxerror, tx.esterror); return rc < 0; }
