// Lets the Neural Engine multiply matrices while the graphics chip does something else.
//
// The programs are small Core ML models that come from memory. The numbers lie in memory that the
// processor and the Neural Engine share, so nothing is copied for a call. Public interfaces only.
#import <CoreML/CoreML.h>
#import <CoreVideo/CoreVideo.h>
#import <pthread.h>
#import <string.h>
#import <time.h>
#include "unpack.h"

#define OUT __attribute__((visibility("default")))

enum { DONE, FAILED, OVER };

static void tell(char *why, long room, NSString *text) { strlcpy(why, text.UTF8String ?: "", (size_t)room); }

static double now(void) { return (double)clock_gettime_nsec_np(CLOCK_UPTIME_RAW) * 1e-9; }

OUT void neural_let_go(void *object) { if (object) CFRelease(object); }

// --- Programs ---------------------------------------------------------------------------------

// From the contents of a model file.
OUT void *neural_program(const void *contents, long size, char *why, long room) {
    @autoreleasepool {
        NSError *error = nil;
        MLModelAsset *asset = [MLModelAsset modelAssetWithSpecificationData:[NSData dataWithBytes:contents length:(size_t)size] error:&error];
        if (!asset) { tell(why, room, error.localizedDescription); return NULL; }
        MLModelConfiguration *how = [MLModelConfiguration new];
        how.computeUnits = MLComputeUnitsCPUAndNeuralEngine;
        dispatch_semaphore_t ready = dispatch_semaphore_create(0);
        __block MLModel *made = nil;
        __block NSError *problem = nil;
        [MLModel loadModelAsset:asset configuration:how completionHandler:^(MLModel *one, NSError *wrong) {
            made = one;
            problem = wrong;
            dispatch_semaphore_signal(ready);
        }];
        dispatch_semaphore_wait(ready, DISPATCH_TIME_FOREVER);
        if (!made) { tell(why, room, problem.localizedDescription); return NULL; }
        return (void *)CFBridgingRetain(made);
    }
}

// Rows of 16 bit numbers, all zero.
OUT void *neural_memory(long rows, long columns) {
    CVPixelBufferRef made = NULL;
    NSDictionary *how = @{(id)kCVPixelBufferIOSurfacePropertiesKey: @{}};
    if (CVPixelBufferCreate(NULL, (size_t)columns, (size_t)rows, kCVPixelFormatType_OneComponent16Half, (__bridge CFDictionaryRef)how, &made)) return NULL;
    CVPixelBufferLockBaseAddress(made, 0);
    memset(CVPixelBufferGetBaseAddress(made), 0, CVPixelBufferGetBytesPerRow(made) * (size_t)rows);
    CVPixelBufferUnlockBaseAddress(made, 0);
    return made;
}

@interface NeuralCall : NSObject
@property MLModel *model;
@property id<MLFeatureProvider> given;
@property MLPredictionOptions *options;
@end
@implementation NeuralCall
@end

// One use of a program with these memories, to be run again and again. The last name is the result.
OUT void *neural_call(void *program, long count, const char **names, void **memories, char *why, long room) {
    @autoreleasepool {
        NSMutableDictionary *given = [NSMutableDictionary new];
        MLMultiArray *array = nil;
        for (long n = 0; n < count; ++n) {
            NSArray *shape = @[@1, @(CVPixelBufferGetHeight(memories[n])), @(CVPixelBufferGetWidth(memories[n]))];
            array = [[MLMultiArray alloc] initWithPixelBuffer:memories[n] shape:shape];
            if (n < count - 1) given[@(names[n])] = array;
        }
        NSError *error = nil;
        NeuralCall *call = [NeuralCall new];
        call.model = (__bridge MLModel *)program;
        call.given = [[MLDictionaryFeatureProvider alloc] initWithDictionary:given error:&error];
        if (!call.given) { tell(why, room, error.localizedDescription); return NULL; }
        call.options = [MLPredictionOptions new];
        call.options.outputBackings = @{@(names[count - 1]): array};
        return (void *)CFBridgingRetain(call);
    }
}

static int run(void *one, char *why, long room) {
    @autoreleasepool {
        NeuralCall *call = (__bridge NeuralCall *)one;
        NSError *error = nil;
        if ([call.model predictionFromFeatures:call.given options:call.options error:&error]) return DONE;
        tell(why, room, error.localizedDescription);
        return FAILED;
    }
}

// --- Who waits for whom -----------------------------------------------------------------------

// One thread unpacks the weights, step by step, into memory that is used again and again. Several
// others take rows of numbers through these steps. Weights stay until all of them were there.
typedef struct {
    pthread_mutex_t lock;
    pthread_cond_t news;
    long steps, users;
    int over;
    // For each step -1 until its weights are there, then how many have used them.
    long *used;
    // How many runs are going on, since when there are none, and for how long that was so in all.
    long running;
    double idle_since, idle;
} Board;

OUT void *neural_board(long steps, long users) {
    Board *board = calloc(1, sizeof(Board));
    pthread_mutex_init(&board->lock, NULL);
    pthread_cond_init(&board->news, NULL);
    board->steps = steps;
    board->users = users;
    board->used = malloc(sizeof(long) * (size_t)steps);
    for (long n = 0; n < steps; ++n) board->used[n] = -1;
    return board;
}

// Everybody who waits comes back, and nobody begins anything.
OUT void neural_stop(void *one) {
    Board *board = one;
    pthread_mutex_lock(&board->lock);
    board->over = 1;
    pthread_cond_broadcast(&board->news);
    pthread_mutex_unlock(&board->lock);
}

// Only when all threads are back.
OUT void neural_end(void *one) {
    Board *board = one;
    pthread_cond_destroy(&board->news);
    pthread_mutex_destroy(&board->lock);
    free(board->used);
    free(board);
}

// For how many seconds the Neural Engine had nothing to do up to now, since it began.
OUT double neural_idle(void *one) {
    Board *board = one;
    pthread_mutex_lock(&board->lock);
    const double idle = board->idle + (board->running == 0 && board->idle_since > 0 ? now() - board->idle_since : 0);
    pthread_mutex_unlock(&board->lock);
    return idle;
}

// Waits until the weights of a step were used by so many. 0 is enough for whoever wants to use them.
static int until(Board *board, long step, long users) {
    pthread_mutex_lock(&board->lock);
    while (!board->over && step >= 0 && board->used[step] < users) pthread_cond_wait(&board->news, &board->lock);
    const int over = board->over;
    pthread_mutex_unlock(&board->lock);
    return over ? OVER : DONE;
}

static void step_on(Board *board, long step) {
    pthread_mutex_lock(&board->lock);
    board->used[step] += 1;
    pthread_cond_broadcast(&board->news);
    pthread_mutex_unlock(&board->lock);
}

static void running(Board *board, long more) {
    pthread_mutex_lock(&board->lock);
    if (more > 0 && board->running == 0 && board->idle_since > 0) board->idle += now() - board->idle_since;
    board->running += more;
    if (board->running == 0) board->idle_since = now();
    pthread_mutex_unlock(&board->lock);
}

// A part of a packed matrix, turned, for one of the memories.
typedef struct {
    const void *weights, *scales, *biases;
    long wide, row, rows, column, columns;
    float scale;
    // Whether the scales are the upper halves of floats.
    int upper;
    void *memory;
} Part;

// So that a library of another build is not taken for the right one.
OUT long neural_size_of_part(void) { return sizeof(Part); }

// Unpacks the weights of a step, as soon as nobody needs those of the step `before` any more.
OUT int neural_fill(void *one, long step, long before, const Part *parts, long count, int threads) {
    Board *board = one;
    if (until(board, before, board->users)) return OVER;
    for (const Part *p = parts; p < parts + count; ++p) {
        CVPixelBufferLockBaseAddress(p->memory, 0);
        unpack_turned(p->weights, p->scales, p->biases, p->upper, p->wide, p->row, p->rows, p->column, p->columns, p->scale,
                      CVPixelBufferGetBaseAddress(p->memory), (long)CVPixelBufferGetBytesPerRow(p->memory) / 2, threads);
        CVPixelBufferUnlockBaseAddress(p->memory, 0);
    }
    step_on(board, step);
    return DONE;
}

// Rows of numbers go through some steps one after the other: from `from` to `x`, through all `calls`, and from `y` to `to`.
OUT int neural_chain(void *one, long first, long count, void **calls, void *x, void *y, const void *from, void *to, long rows, char *why, long room) {
    static __thread int ready = 0;
    if (!ready) { pthread_set_qos_class_self_np(QOS_CLASS_USER_INITIATED, 0); ready = 1; }
    Board *board = one;
    const size_t wide = CVPixelBufferGetWidth(x) * 2, high = CVPixelBufferGetHeight(x);
    CVPixelBufferLockBaseAddress(x, 0);
    char *into = CVPixelBufferGetBaseAddress(x);
    const size_t step = CVPixelBufferGetBytesPerRow(x);
    for (size_t row = 0; row < (size_t)rows; ++row) memcpy(into + row * step, (const char *)from + row * wide, wide);
    // What is not needed must not hold numbers from before, or they could grow beyond all bounds.
    for (size_t row = (size_t)rows; row < high; ++row) memset(into + row * step, 0, wide);
    CVPixelBufferUnlockBaseAddress(x, 0);
    for (long n = 0; n < count; ++n) {
        if (until(board, first + n, 0)) return OVER;
        running(board, 1);
        const int wrong = run(calls[n], why, room);
        running(board, -1);
        if (wrong) { neural_stop(board); return FAILED; }
        step_on(board, first + n);
    }
    CVPixelBufferLockBaseAddress(y, kCVPixelBufferLock_ReadOnly);
    const char *found = CVPixelBufferGetBaseAddress(y);
    const size_t apart = CVPixelBufferGetBytesPerRow(y);
    for (size_t row = 0; row < (size_t)rows; ++row) memcpy((char *)to + row * wide, found + row * apart, wide);
    CVPixelBufferUnlockBaseAddress(y, kCVPixelBufferLock_ReadOnly);
    return DONE;
}
