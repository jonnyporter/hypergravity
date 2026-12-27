#import <AppKit/AppKit.h>

static NSBundle *HGApp(void) {
    NSURL *plugins = [NSBundle bundleForClass:NSClassFromString(@"HGDockTile")].bundleURL.URLByDeletingLastPathComponent;
    return [NSBundle bundleWithURL:plugins.URLByDeletingLastPathComponent.URLByDeletingLastPathComponent];
}

/// The icon somebody chose in the app's settings. Nothing stands for the app's own.
static NSString *HGChosenIcon(NSBundle *app) {
    CFStringRef domain = (__bridge CFStringRef)app.bundleIdentifier;
    if (!domain) return nil;
    CFPreferencesAppSynchronize(domain);
    id saved = CFBridgingRelease(CFPreferencesCopyAppValue(CFSTR("AppIconChoice"), domain));
    return [saved isEqual:@"AppIconLens"] || [saved isEqual:@"AppIconWaves"] ? saved : nil;
}

@interface HGIconView : NSView
@end

@implementation HGIconView
- (void)drawRect:(NSRect)rect {
    NSBundle *app = HGApp();
    NSString *name = HGChosenIcon(app);
    if (!name) return;
    NSAppearanceName style = [self.effectiveAppearance bestMatchFromAppearancesWithNames:
                              @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]];
    NSString *look = [style isEqual:NSAppearanceNameDarkAqua] ? @"Dark" : @"Default";
    NSURL *url = [app URLForResource:[NSString stringWithFormat:@"%@-%@", name, look] withExtension:@"png"];
    NSImage *image = url ? [[NSImage alloc] initWithContentsOfURL:url] : nil;
    if (!image) return;
    // The picture reaches its edges. Every icon in the Dock has a margin and a soft shadow, see DeviceIcon.framed.
    CGFloat unit = NSWidth(self.bounds) / 1024;
    NSShadow *shadow = [NSShadow new];
    shadow.shadowOffset = NSMakeSize(0, -8 * unit);
    shadow.shadowBlurRadius = 34 * unit;
    shadow.shadowColor = [NSColor colorWithWhite:0 alpha:0.3];
    [NSGraphicsContext saveGraphicsState];
    [shadow set];
    [image drawInRect:NSInsetRect(self.bounds, 100 * unit, 100 * unit)];
    [NSGraphicsContext restoreGraphicsState];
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
    [center addObserver:self selector:@selector(refresh:) name:@"net.oovra.hypergravity.icon" object:nil];
    [self refresh:nil];
}
- (void)refresh:(NSNotification *)note {
    // The Dock draws the app's own icon best by itself, like any other.
    self.tile.contentView = HGChosenIcon(HGApp()) ? [HGIconView new] : nil;
    [self.tile display];
}
@end
