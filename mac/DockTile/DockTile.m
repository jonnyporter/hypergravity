#import <AppKit/AppKit.h>

@interface HGIconView : NSView
@end

@implementation HGIconView
- (void)drawRect:(NSRect)rect {
    NSURL *plugins = [NSBundle bundleForClass:self.class].bundleURL.URLByDeletingLastPathComponent;
    NSBundle *app = [NSBundle bundleWithURL:plugins.URLByDeletingLastPathComponent.URLByDeletingLastPathComponent];
    CFStringRef domain = (__bridge CFStringRef)app.bundleIdentifier;
    if (!domain) return;
    CFPreferencesAppSynchronize(domain);
    id saved = CFBridgingRelease(CFPreferencesCopyAppValue(CFSTR("AppIconChoice"), domain));
    NSString *name = [saved isEqual:@"AppIconLens"] || [saved isEqual:@"AppIconWaves"] ? saved : @"AppIcon";
    NSAppearanceName style = [self.effectiveAppearance bestMatchFromAppearancesWithNames:
                              @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]];
    NSString *look = [style isEqual:NSAppearanceNameDarkAqua] ? @"Dark" : @"Default";
    NSString *file = [NSString stringWithFormat:@"%@-%@", name, look];
    NSURL *url = [app URLForResource:file withExtension:@"png"];
    NSImage *image = url ? [[NSImage alloc] initWithContentsOfURL:url] : nil;
    [image drawInRect:self.bounds];
}
@end

@interface HGDockTile : NSObject <NSDockTilePlugIn>
@property (weak) NSDockTile *tile;
@end

@implementation HGDockTile
- (void)setDockTile:(NSDockTile *)tile {
    NSDistributedNotificationCenter *center = NSDistributedNotificationCenter.defaultCenter;
    [center removeObserver:self];
    self.tile.contentView = nil;
    self.tile = tile;
    if (!tile) return;
    tile.contentView = [HGIconView new];
    [center addObserver:self selector:@selector(refresh:) name:@"net.oovra.hypergravity.icon" object:nil];
    [tile display];
}
- (void)refresh:(NSNotification *)note {
    [self.tile display];
}
@end
