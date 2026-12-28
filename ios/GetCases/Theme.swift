import SwiftUI
import UIKit

/// The Android app's paper, ink and blue (reader.css has the same).
enum Theme {
    static let paper = shade(0xFFFDF8, 0x14161A)
    static let ink = shade(0x1D1B18, 0xE4E1DA)
    static let faint = shade(0x6B665D, 0xA5A198)
    static let blue = shade(0x1F4E8C, 0x9DC1F5)
    static let rule = shade(0xDDD6C8, 0x34373D)
    /// What stands on the paper: a button, a sheet.
    static let raised = shade(0xF6F1E6, 0x1D2026)
    /// Around the pages of a scan.
    static let desk = shade(0xD9D5CC, 0x101114)

    private static func shade(_ light: Int, _ dark: Int) -> UIColor {
        UIColor { $0.userInterfaceStyle == .dark ? color(dark) : color(light) }
    }
    private static func color(_ rgb: Int) -> UIColor {
        UIColor(red: CGFloat(rgb >> 16 & 255) / 255, green: CGFloat(rgb >> 8 & 255) / 255,
                blue: CGFloat(rgb & 255) / 255, alpha: 1)
    }

    /// The color of a writing of *kind*, as reader.css has its heading.
    static func kind(_ kind: String) -> Color {
        switch kind {
        case "majority", "plurality": .accent
        case "concurrence": Color(shade(0x2F7D4F, 0x8FD0A8))
        case "dissent": Color(shade(0xB3452E, 0xEC9A86))
        default: .faint
        }
    }

    /// The titles over the lists are set as the names of cases are.
    static func setTitles() {
        let serif = { (size: CGFloat, style: UIFont.TextStyle) in
            UIFontMetrics(forTextStyle: style).scaledFont(for: UIFont(name: "Charter-Bold", size: size)
                ?? .boldSystemFont(ofSize: size))
        }
        UINavigationBar.appearance().largeTitleTextAttributes = [.font: serif(32, .largeTitle)]
        UINavigationBar.appearance().titleTextAttributes = [.font: serif(18, .headline)]
    }
}

extension ShapeStyle where Self == Color {
    static var paper: Color { Color(Theme.paper) }
    static var ink: Color { Color(Theme.ink) }
    static var faint: Color { Color(Theme.faint) }
    static var accent: Color { Color(Theme.blue) }
    static var rule: Color { Color(Theme.rule) }
    static var raised: Color { Color(Theme.raised) }
}

extension Font {
    /// How the name of a case is set.
    static let caseName = Font.custom("Charter-Roman", size: 18, relativeTo: .body)
    static let prose = Font.custom("Charter-Roman", size: 17, relativeTo: .body)
    static func serif(_ size: CGFloat) -> Font { .custom("Charter-Roman", size: size, relativeTo: .title) }
}
