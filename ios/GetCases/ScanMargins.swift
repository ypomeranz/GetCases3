import PDFKit

/// The margins of a scan, which are left out: on a phone they would leave its
/// words too small to read.
///
/// The words of a book's pages are all of one width, but where on the page
/// they are is another matter: a scan's pages were not laid down alike.  So
/// each page is cut about its own words, all to one width.
enum ScanMargins {
    /// Leaves out what is outside the words, with a little let be around them.
    static func trim(_ document: PDFDocument) {
        let pages = (0..<document.pageCount).compactMap(document.page(at:)).filter { $0.rotation == 0 }
        guard let size = middle(pages.map { $0.bounds(for: .cropBox) }, by: \.width) else { return }
        let alike = pages.filter { abs($0.bounds(for: .cropBox).width - size.width) < size.width * 0.15 }
        let unseen = hasUnseen(alike)
        let boxes: [CGRect?] = alike.map { unseen ? printed($0) : words($0) }

        // The ordinary pages; others are blank, or pictures, or set across.
        guard let usual = middle(boxes.compactMap { $0 }, by: \.width)?.width, usual > size.width * 0.3 else { return }
        let isOrdinary = { (box: CGRect) in abs(box.width - usual) < usual * 0.08 }
        var ordinary: [(page: CGRect, words: CGRect)] = []
        for (page, box) in zip(alike, boxes) {
            if let box, isOrdinary(box) { ordinary.append((page.bounds(for: .cropBox), box)) }
        }
        guard ordinary.count * 2 > alike.count else { return }
        let room = size.width * 0.035
        let width = ordinary.map(\.words.width).max()! + 2 * room
        let height = ordinary.map(\.words.height).max()! + 2 * room
        let over = ordinary.map { $0.page.maxY - $0.words.maxY }.sorted()[ordinary.count / 2]
        let left = ordinary.map { $0.words.minX - $0.page.minX }.min()!
        let right = ordinary.map { $0.words.maxX - $0.page.minX }.max()!

        for (page, box) in zip(alike, boxes) {
            let whole = page.bounds(for: .cropBox)
            var kept = whole
            if let box, isOrdinary(box) {
                kept.origin.x = box.midX - width / 2
                kept.size.width = width
                // From where the words of the others begin, for a picture over these.
                let top = min(max(box.maxY, whole.maxY - over) + room, whole.maxY)
                let bottom = min(top - height, box.minY - room)
                kept.origin.y = bottom
                kept.size.height = top - bottom
            } else {
                // Its own words do not tell: as wide as all the others' places.
                kept.origin.x = whole.minX + left - room
                kept.size.width = right - left + 2 * room
                if let box { kept = kept.union(box.insetBy(dx: -room, dy: 0)) }
            }
            kept = kept.intersection(whole)
            if !kept.isEmpty { page.setBounds(kept, for: .cropBox) }
        }
    }

    /// Where the words of a page are, or nil for one with none.
    static func words(_ page: PDFPage) -> CGRect? {
        let all = NSRange(location: 0, length: page.numberOfCharacters)
        guard all.length > 0, let box = page.selection(for: all)?.bounds(for: page), !box.isEmpty else { return nil }
        return box
    }

    /// Whether words that do not show are among the others: the Government's
    /// own files have the printer's notes, unseen, over the top of each page.
    private static func hasUnseen(_ pages: [PDFPage]) -> Bool {
        let some = Set([pages.count / 3, pages.count / 2, pages.count * 2 / 3])
        return some.contains { at in
            guard pages.indices.contains(at), let all = words(pages[at]), let seen = printed(pages[at]) else { return false }
            return all.maxY - seen.maxY > 20 || seen.minY - all.minY > 20
        }
    }

    /// Where the words of a page that show are: those that are over ink.
    static func printed(_ page: PDFPage) -> CGRect? {
        guard let words = words(page) else { return nil }
        let size = page.bounds(for: .cropBox)
        let (wide, high) = (Int(size.width / 2), Int(size.height / 2))
        var dots = [UInt8](repeating: 255, count: wide * high)
        let drawn = dots.withUnsafeMutableBytes { room in
            guard let context = CGContext(data: room.baseAddress, width: wide, height: high, bitsPerComponent: 8,
                                          bytesPerRow: wide, space: CGColorSpaceCreateDeviceGray(),
                                          bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
            context.scaleBy(x: 0.5, y: 0.5)
            page.draw(with: .cropBox, to: context)
            return true
        }
        guard drawn else { return words }
        // The dots are in rows from the top down, the page from the bottom up.
        var (left, right, top, bottom) = (wide, -1, high, -1)
        for y in 0..<high {
            for x in 0..<wide where dots[y * wide + x] < 200 {
                (left, right) = (min(left, x), max(right, x))
                (top, bottom) = (min(top, y), max(bottom, y))
            }
        }
        if right < 0 { return nil }
        let ink = CGRect(x: size.minX + CGFloat(left) * 2, y: size.maxY - CGFloat(bottom + 1) * 2,
                         width: CGFloat(right - left + 1) * 2, height: CGFloat(bottom - top + 1) * 2)
        let both = words.intersection(ink)
        return both.isEmpty ? nil : both
    }

    private static func middle(_ boxes: [CGRect], by: (CGRect) -> CGFloat) -> CGRect? {
        boxes.isEmpty ? nil : boxes.sorted { by($0) < by($1) }[boxes.count / 2]
    }
}
