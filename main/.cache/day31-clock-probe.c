#define _GNU_SOURCE
#include <pthread.h>
#include <stdio.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

static pthread_barrier_t gate;
static int failures[16];
static void* first_read(void* argument) {
    long index=(long)argument;
    struct timespec now,coarse,mono;
    struct timeval wall;
    pthread_barrier_wait(&gate);
    failures[index] = clock_gettime(CLOCK_REALTIME,&now) ||
        clock_gettime(CLOCK_REALTIME_COARSE,&coarse) ||
        clock_gettime(CLOCK_MONOTONIC,&mono) || gettimeofday(&wall,NULL);
    if (now.tv_nsec<0 || now.tv_nsec>=1000000000L ||
        wall.tv_usec<0 || wall.tv_usec>=1000000L) failures[index]=1;
    return NULL;
}
static double seconds(struct timespec value) {return value.tv_sec+value.tv_nsec/1000000000.0;}
int main(void) {
    pthread_t threads[16];
    pthread_barrier_init(&gate,NULL,16);
    for(long i=0;i<16;++i) pthread_create(&threads[i],NULL,first_read,(void*)i);
    int failed=0;
    for(int i=0;i<16;++i) {pthread_join(threads[i],NULL);failed+=failures[i];}
    pthread_barrier_destroy(&gate);
    struct timespec wall0,wall1,mono0,mono1,coarse;
    struct timeval tv;
    clock_gettime(CLOCK_REALTIME,&wall0);clock_gettime(CLOCK_MONOTONIC,&mono0);
    usleep(350000);
    clock_gettime(CLOCK_REALTIME,&wall1);clock_gettime(CLOCK_MONOTONIC,&mono1);
    clock_gettime(CLOCK_REALTIME_COARSE,&coarse);gettimeofday(&tv,NULL);
    time_t stamp=time(NULL);
    printf("{\"realtime_elapsed\":%.9f,\"monotonic_elapsed\":%.9f,\"gettimeofday_difference\":%.9f,\"coarse_difference\":%.9f,\"time_difference\":%ld,\"concurrent_initialization_failures\":%d}\n",
        seconds(wall1)-seconds(wall0),seconds(mono1)-seconds(mono0),
        tv.tv_sec+tv.tv_usec/1000000.0-seconds(wall1),seconds(coarse)-seconds(wall1),
        (long)(stamp-wall1.tv_sec),failed);
    return failed?1:0;
}