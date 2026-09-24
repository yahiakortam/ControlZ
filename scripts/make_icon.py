"""Draw the app's geometric undo mark with native vector paths."""
from pathlib import Path
from AppKit import NSImage, NSBezierPath, NSColor, NSMakeRect, NSBitmapImageRep, NSPNGFileType
root = Path(__file__).resolve().parents[1]
icons = root / 'build/ControlZ.iconset'
icons.mkdir(parents=True, exist_ok=True)
for size in (16,32,64,128,256,512,1024):
    image = NSImage.alloc().initWithSize_((size,size))
    image.lockFocus()
    scale = size / 1024
    NSColor.colorWithCalibratedRed_green_blue_alpha_(.095,.086,.12,1).set()
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(35*scale,35*scale,954*scale,954*scale),220*scale,220*scale).fill()
    NSColor.colorWithCalibratedRed_green_blue_alpha_(.76,.65,1,1).set()
    path = NSBezierPath.bezierPath()
    path.setLineWidth_(75*scale)
    path.setLineCapStyle_(1)
    path.setLineJoinStyle_(1)
    path.moveToPoint_((300*scale,650*scale))
    path.curveToPoint_controlPoint1_controlPoint2_((740*scale,405*scale),(625*scale,805*scale),(835*scale,635*scale))
    path.curveToPoint_controlPoint1_controlPoint2_((380*scale,302*scale),(660*scale,250*scale),(510*scale,255*scale))
    path.stroke()
    arrow = NSBezierPath.bezierPath()
    arrow.moveToPoint_((410*scale,825*scale))
    arrow.lineToPoint_((235*scale,610*scale))
    arrow.lineToPoint_((511*scale,571*scale))
    arrow.closePath()
    arrow.fill()
    image.unlockFocus()
    png = NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation()).representationUsingType_properties_(NSPNGFileType,{})
    if size<=512:
        png.writeToFile_atomically_(str(icons / f'icon_{size}x{size}.png'),True)
    if size>=32:
        png.writeToFile_atomically_(str(icons / f'icon_{size//2}x{size//2}@2x.png'),True)
