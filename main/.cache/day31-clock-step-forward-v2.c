#define _GNU_SOURCE
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/time.h>
#include <sys/syscall.h>
#include <unistd.h>
static char step_file[4096];
__attribute__((constructor)) static void capture(void) { const char* path=getenv("ARENA_PRIVATE_CLOCK_STEP_FILE"); if(path)strncpy(step_file,path,sizeof(step_file)-1); }
static int stepped(void) {return step_file[0] && syscall(SYS_access,step_file,F_OK)==0;}
int clock_gettime(clockid_t id,struct timespec* value) {
    int result=(int)syscall(SYS_clock_gettime,id,value);
    if(result==0 && (id==CLOCK_REALTIME || id==CLOCK_REALTIME_COARSE) && stepped()) value->tv_sec+=6;
    return result;
}
int gettimeofday(struct timeval* value,void* zone) {
    int result=(int)syscall(SYS_gettimeofday,value,zone);
    if(result==0 && stepped()) value->tv_sec+=6;
    return result;
}
time_t time(time_t* value) {
    struct timespec stamp;
    if(clock_gettime(CLOCK_REALTIME,&stamp)!=0)return(time_t)-1;
    if(value)*value=stamp.tv_sec;
    return stamp.tv_sec;
}