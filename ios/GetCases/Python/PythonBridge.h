// The one door between the app and its Python (see python/ios_bridge.py).

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// What Python calls the app through, on whichever thread it is on.
@protocol PythonHost
/// Something a call has to say before it answers: `what` and its JSON array.
- (void)tell:(NSInteger)token what:(NSString *)what json:(NSString *)json;
/// Google Scholar's page at `url`, as mobile_scholar.py asks for it.  Waits.
- (NSString *)fetch:(NSString *)url solve:(BOOL)solve;
@end

@interface PythonBridge : NSObject

/// Starts Python with its library in `library` and the app's modules in
/// `paths`; `home` is the folder it is to keep its files in.  Once only.
/// What went wrong, or nil.
+ (nullable NSString *)startWithLibrary:(NSString *)library
                                  paths:(NSArray<NSString *> *)paths
                                   home:(NSString *)home
                                   host:(id<PythonHost>)host;

/// What mobile_app's function `name` answers to the JSON array `arguments`,
/// as {"value"} or {"error"}.  `token` is given back with what it tells the
/// app meanwhile; 0 if it has nothing to tell.  Not for the main thread.
+ (NSString *)call:(NSString *)name arguments:(NSString *)arguments token:(NSInteger)token;

@end

NS_ASSUME_NONNULL_END
