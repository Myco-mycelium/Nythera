//! Bounded Java-style regular expressions for `String.matches`,
//! `replaceAll`, `replaceFirst` and `split`.
//!
//! Supported syntax: literals, `.`, `^`, `$`, character classes with ranges
//! and negation, predefined classes `\d \D \w \W \s \S`, the escapes `\t \n
//! \r \f \e \a \xhh` and escaped punctuation, capturing groups `(...)`,
//! named groups `(?<name>...)`, non-capturing groups `(?:...)`, positive and
//! negative lookahead `(?=...)` `(?!...)`, fixed-width positive and negative
//! lookbehind `(?<=...)` `(?<!...)`, numbered backreferences `\1`..`\9`,
//! named backreferences `\k<name>`, flags `(?i)` `(?m)` `(?s)` `(?x)` `(?u)`
//! `(?U)` `(?d)` and their scoped `(?i:...)` / negated `(?-i)` forms, the
//! anchors `\A \z \Z`, alternation, greedy and lazy quantifiers
//! `* + ? {m} {m,} {m,n}`, and word boundaries `\b \B`. Case-insensitive
//! matching folds ASCII letters only unless `(?u)` (`UNICODE_CASE`) is on, in
//! which case it uses Unicode simple case folding (one code point to one code
//! point, as Java's Pattern does). `(?U)` (`UNICODE_CHARACTER_CLASS`) makes
//! `\d`, `\w`, `\s` and `\b` use Unicode definitions and implies
//! `(?u)`. `(?d)` (`UNIX_LINES`) makes only `\n` a line terminator.
//! Unsupported constructs (variable-width lookbehind, unknown flags or names)
//! return `Err(())`, so the caller raises a catchable `IllegalArgumentException`
//! instead of guessing.
//!
//! Matching is on Unicode code points decoded from UTF-16 code units. Without
//! the Java `MULTILINE`, `DOTALL`, `UNICODE_CHARACTER_CLASS` or `UNIX_LINES`
//! flags, `^` and `$` use the default input boundaries, `.` does not match
//! line terminators, and `\d`, `\w`, `\s` are ASCII classes, as in Java's
//! default pattern.

use alloc::boxed::Box;
use alloc::vec;
use alloc::vec::Vec;

const MAX_GROUPS: usize = 32;
const MAX_REPEAT: usize = 1000;
const MAX_STEPS: usize = 200_000;

#[derive(Clone, Copy)]
struct Flags {
    insensitive: bool,
    multiline: bool,
    dotall: bool,
    comments: bool,
    unicode_case: bool,
    unicode_class: bool,
    unix_lines: bool,
}

impl Flags {
    const NONE: Flags = Flags {
        insensitive: false,
        multiline: false,
        dotall: false,
        comments: false,
        unicode_case: false,
        unicode_class: false,
        unix_lines: false,
    };
}

#[derive(Clone)]
enum ClassItem {
    Range(u32, u32),
    Digit { negate: bool, unicode: bool },
    Word { negate: bool, unicode: bool },
    Space { negate: bool, unicode: bool },
}

#[derive(Clone)]
enum Node {
    Empty,
    Literal {
        cp: u32,
        insensitive: bool,
        unicode_case: bool,
    },
    Any {
        dotall: bool,
        unix_lines: bool,
    },
    Start {
        multiline: bool,
        unix_lines: bool,
    },
    End {
        multiline: bool,
        unix_lines: bool,
    },
    BeginInput,
    EndInput,
    EndInputFinalTerminator {
        unix_lines: bool,
    },
    Boundary {
        want: bool,
        unicode_class: bool,
    },
    Class {
        negated: bool,
        items: Vec<ClassItem>,
        insensitive: bool,
        unicode_case: bool,
    },
    Group {
        index: Option<usize>,
        node: Box<Node>,
    },
    Concat(Vec<Node>),
    Alt(Vec<Node>),
    Repeat {
        node: Box<Node>,
        min: usize,
        max: Option<usize>,
        greedy: bool,
    },
    Look {
        ahead: bool,
        positive: bool,
        node: Box<Node>,
        width: usize,
    },
    Backref {
        group: usize,
        insensitive: bool,
        unicode_case: bool,
    },
}

/// A compiled pattern.
pub struct Regex {
    root: Node,
    groups: usize,
    names: Vec<(Vec<u32>, usize)>,
}

/// One match in UTF-16 code unit offsets. `groups[0]` is capture group 1.
#[derive(Clone)]
pub struct Match {
    pub start: usize,
    pub end: usize,
    pub groups: Vec<Option<(usize, usize)>>,
}

enum ClassAtom {
    Cp(u32),
    Item(ClassItem),
}

fn decode_units(units: &[u16]) -> Vec<u32> {
    let mut out = Vec::new();
    let mut index = 0usize;
    while index < units.len() {
        let (cp, length) = next_cp(units, index).unwrap_or((units[index] as u32, 1));
        out.push(cp);
        index += length;
    }
    out
}

fn next_cp(units: &[u16], pos: usize) -> Option<(u32, usize)> {
    let unit = *units.get(pos)?;
    if (0xd800..=0xdbff).contains(&unit) {
        if let Some(&low) = units.get(pos + 1) {
            if (0xdc00..=0xdfff).contains(&low) {
                let cp = 0x10000
                    + (((unit as u32 - 0xd800) << 10) | (low as u32 - 0xdc00));
                return Some((cp, 2));
            }
        }
    }
    Some((unit as u32, 1))
}

fn prev_cp(units: &[u16], pos: usize) -> Option<u32> {
    if pos == 0 || pos > units.len() {
        return None;
    }
    let last = units[pos - 1];
    if (0xdc00..=0xdfff).contains(&last) && pos >= 2 {
        let high = units[pos - 2];
        if (0xd800..=0xdbff).contains(&high) {
            return Some(
                0x10000 + (((high as u32 - 0xd800) << 10) | (last as u32 - 0xdc00)),
            );
        }
    }
    Some(last as u32)
}

fn is_line_terminator(cp: u32, unix_lines: bool) -> bool {
    if unix_lines {
        cp == 0x0a
    } else {
        matches!(cp, 0x0a | 0x0d | 0x85 | 0x2028 | 0x2029)
    }
}

fn is_ascii_word(cp: u32) -> bool {
    cp == b'_' as u32
        || (b'a' as u32..=b'z' as u32).contains(&cp)
        || (b'A' as u32..=b'Z' as u32).contains(&cp)
        || (b'0' as u32..=b'9' as u32).contains(&cp)
}

fn is_unicode_word(cp: u32) -> bool {
    use crate::experimental::char_map;
    if char_map::is_alphabetic(cp) || cp == 0x200c || cp == 0x200d {
        return true;
    }
    matches!(char_map::type_of(cp), 6 | 7 | 8 | 9 | 23)
}

fn is_word_class(cp: u32, unicode: bool) -> bool {
    if unicode {
        is_unicode_word(cp)
    } else {
        is_ascii_word(cp)
    }
}

fn is_space(cp: u32) -> bool {
    matches!(cp, 0x09 | 0x0a | 0x0b | 0x0c | 0x0d | 0x20)
}

fn is_unicode_space(cp: u32) -> bool {
    matches!(
        cp,
        0x09..=0x0d
            | 0x20
            | 0x85
            | 0xa0
            | 0x1680
            | 0x2000..=0x200a
            | 0x2028
            | 0x2029
            | 0x202f
            | 0x205f
            | 0x3000
    )
}

fn is_space_class(cp: u32, unicode: bool) -> bool {
    if unicode {
        is_unicode_space(cp)
    } else {
        is_space(cp)
    }
}

fn is_digit(cp: u32) -> bool {
    (b'0' as u32..=b'9' as u32).contains(&cp)
}

fn is_digit_class(cp: u32, unicode: bool) -> bool {
    if unicode {
        crate::experimental::char_map::is_digit(cp)
    } else {
        is_digit(cp)
    }
}

fn ascii_lower(cp: u32) -> u32 {
    if (b'A' as u32..=b'Z' as u32).contains(&cp) {
        cp + 32
    } else {
        cp
    }
}

fn ascii_upper(cp: u32) -> u32 {
    if (b'a' as u32..=b'z' as u32).contains(&cp) {
        cp - 32
    } else {
        cp
    }
}

fn simple_upper(cp: u32) -> u32 {
    match crate::experimental::case_map::upper(cp) {
        Some(mapped) if mapped.len == 1 => mapped.units[0],
        _ => cp,
    }
}

fn simple_lower(cp: u32) -> u32 {
    match crate::experimental::case_map::lower(cp) {
        Some(mapped) if mapped.len == 1 => mapped.units[0],
        _ => cp,
    }
}

fn case_fold(cp: u32) -> u32 {
    simple_lower(simple_upper(cp))
}

fn literal_matches(expected: u32, cp: u32, insensitive: bool, unicode_case: bool) -> bool {
    if cp == expected {
        return true;
    }
    if !insensitive {
        return false;
    }
    if unicode_case {
        case_fold(cp) == case_fold(expected)
    } else {
        ascii_lower(cp) == ascii_lower(expected)
    }
}

fn is_flag_symbol(cp: u32) -> bool {
    cp == b'-' as u32
        || (b'a' as u32..=b'z' as u32).contains(&cp)
        || (b'A' as u32..=b'Z' as u32).contains(&cp)
}

struct Parser {
    cps: Vec<u32>,
    pos: usize,
    groups: usize,
    names: Vec<(Vec<u32>, usize)>,
    flags: Flags,
}

impl Parser {
    fn peek(&self) -> Option<u32> {
        self.cps.get(self.pos).copied()
    }

    fn next(&mut self) -> Option<u32> {
        let value = self.peek()?;
        self.pos += 1;
        Some(value)
    }

    fn skip_ignorable(&mut self) {
        if !self.flags.comments {
            return;
        }
        loop {
            match self.peek() {
                Some(cp) if is_space(cp) => {
                    self.pos += 1;
                }
                Some(cp) if cp == b'#' as u32 => {
                    self.pos += 1;
                    while let Some(next) = self.peek() {
                        self.pos += 1;
                        if is_line_terminator(next, self.flags.unix_lines) {
                            break;
                        }
                    }
                }
                _ => break,
            }
        }
    }

    fn parse_alt(&mut self) -> Result<Node, ()> {
        let mut branches = vec![self.parse_concat()?];
        loop {
            self.skip_ignorable();
            if self.peek() != Some(b'|' as u32) {
                break;
            }
            self.pos += 1;
            branches.push(self.parse_concat()?);
        }
        if branches.len() == 1 {
            Ok(branches.remove(0))
        } else {
            Ok(Node::Alt(branches))
        }
    }

    fn parse_concat(&mut self) -> Result<Node, ()> {
        let mut items = Vec::new();
        loop {
            self.skip_ignorable();
            match self.peek() {
                None => break,
                Some(cp) if cp == b')' as u32 || cp == b'|' as u32 => break,
                _ => {}
            }
            items.push(self.parse_quantified()?);
        }
        if items.is_empty() {
            Ok(Node::Empty)
        } else if items.len() == 1 {
            Ok(items.remove(0))
        } else {
            Ok(Node::Concat(items))
        }
    }

    fn parse_digits(&mut self) -> Result<usize, ()> {
        let mut value = 0usize;
        let mut count = 0usize;
        while let Some(cp) = self.peek() {
            if !is_digit(cp) {
                break;
            }
            let digit = (cp - b'0' as u32) as usize;
            value = value.saturating_mul(10).saturating_add(digit);
            if value > MAX_REPEAT {
                return Err(());
            }
            count += 1;
            self.pos += 1;
        }
        if count == 0 {
            return Err(());
        }
        Ok(value)
    }

    fn parse_quantified(&mut self) -> Result<Node, ()> {
        let atom = self.parse_atom()?;
        self.skip_ignorable();
        let (min, max) = match self.peek() {
            Some(cp) if cp == b'*' as u32 => {
                self.pos += 1;
                (0usize, None)
            }
            Some(cp) if cp == b'+' as u32 => {
                self.pos += 1;
                (1usize, None)
            }
            Some(cp) if cp == b'?' as u32 => {
                self.pos += 1;
                (0usize, Some(1usize))
            }
            Some(cp) if cp == b'{' as u32 => {
                self.pos += 1;
                self.skip_ignorable();
                let min = self.parse_digits()?;
                self.skip_ignorable();
                let max = if self.peek() == Some(b'}' as u32) {
                    self.pos += 1;
                    Some(min)
                } else if self.peek() == Some(b',' as u32) {
                    self.pos += 1;
                    self.skip_ignorable();
                    if self.peek() == Some(b'}' as u32) {
                        self.pos += 1;
                        None
                    } else {
                        let max = self.parse_digits()?;
                        self.skip_ignorable();
                        if self.next() != Some(b'}' as u32) || max < min {
                            return Err(());
                        }
                        Some(max)
                    }
                } else {
                    return Err(());
                };
                (min, max)
            }
            _ => return Ok(atom),
        };
        self.skip_ignorable();
        let greedy = if self.peek() == Some(b'?' as u32) {
            self.pos += 1;
            false
        } else {
            true
        };
        self.skip_ignorable();
        match self.peek() {
            Some(cp)
                if cp == b'*' as u32
                    || cp == b'+' as u32
                    || cp == b'?' as u32
                    || cp == b'{' as u32 =>
            {
                return Err(());
            }
            _ => {}
        }
        Ok(Node::Repeat {
            node: Box::new(atom),
            min,
            max,
            greedy,
        })
    }

    fn parse_atom(&mut self) -> Result<Node, ()> {
        let cp = self.next().ok_or(())?;
        match cp as u8 {
            b'(' if cp == b'(' as u32 => {
                if self.peek() == Some(b'?' as u32) {
                    self.pos += 1;
                    match self.peek() {
                        Some(glyph) if glyph == b':' as u32 => {
                            self.pos += 1;
                            let saved = self.flags;
                            let node = self.parse_alt()?;
                            self.flags = saved;
                            if self.next() != Some(b')' as u32) {
                                return Err(());
                            }
                            return Ok(Node::Group {
                                index: None,
                                node: Box::new(node),
                            });
                        }
                        Some(glyph) if glyph == b'=' as u32 || glyph == b'!' as u32 => {
                            self.pos += 1;
                            let positive = glyph == b'=' as u32;
                            let saved = self.flags;
                            let node = self.parse_alt()?;
                            self.flags = saved;
                            if self.next() != Some(b')' as u32) {
                                return Err(());
                            }
                            return Ok(Node::Look {
                                ahead: true,
                                positive,
                                node: Box::new(node),
                                width: 0,
                            });
                        }
                        Some(glyph) if glyph == b'<' as u32 => {
                            self.pos += 1;
                            match self.peek() {
                                Some(next) if next == b'=' as u32 || next == b'!' as u32 => {
                                    self.pos += 1;
                                    let positive = next == b'=' as u32;
                                    let saved = self.flags;
                                    let node = self.parse_alt()?;
                                    self.flags = saved;
                                    if self.next() != Some(b')' as u32) {
                                        return Err(());
                                    }
                                    let width = fixed_width(&node)?;
                                    return Ok(Node::Look {
                                        ahead: false,
                                        positive,
                                        node: Box::new(node),
                                        width,
                                    });
                                }
                                _ => {
                                    let mut name = Vec::new();
                                    while let Some(chunk) = self.peek() {
                                        if chunk == b'>' as u32 {
                                            break;
                                        }
                                        name.push(chunk);
                                        self.pos += 1;
                                    }
                                    if name.is_empty() || self.next() != Some(b'>' as u32) {
                                        return Err(());
                                    }
                                    let first = name[0];
                                    let first_ok = (b'a' as u32..=b'z' as u32)
                                        .contains(&first)
                                        || (b'A' as u32..=b'Z' as u32).contains(&first);
                                    let rest_ok = name[1..].iter().all(|unit| {
                                        (b'a' as u32..=b'z' as u32).contains(unit)
                                            || (b'A' as u32..=b'Z' as u32).contains(unit)
                                            || (b'0' as u32..=b'9' as u32).contains(unit)
                                    });
                                    if !first_ok || !rest_ok {
                                        return Err(());
                                    }
                                    if self.names.iter().any(|(existing, _)| *existing == name) {
                                        return Err(());
                                    }
                                    self.groups += 1;
                                    if self.groups > MAX_GROUPS {
                                        return Err(());
                                    }
                                    let index = self.groups;
                                    self.names.push((name, index));
                                    let saved = self.flags;
                                    let node = self.parse_alt()?;
                                    self.flags = saved;
                                    if self.next() != Some(b')' as u32) {
                                        return Err(());
                                    }
                                    return Ok(Node::Group {
                                        index: Some(index),
                                        node: Box::new(node),
                                    });
                                }
                            }
                        }
                        Some(glyph) if is_flag_symbol(glyph) => {
                            let mut new_flags = self.flags;
                            let mut negate = false;
                            loop {
                                let symbol = self.peek().ok_or(())?;
                                if symbol == b'-' as u32 {
                                    if negate {
                                        return Err(());
                                    }
                                    negate = true;
                                    self.pos += 1;
                                } else if symbol == b'i' as u32 {
                                    new_flags.insensitive = !negate;
                                    self.pos += 1;
                                } else if symbol == b'm' as u32 {
                                    new_flags.multiline = !negate;
                                    self.pos += 1;
                                } else if symbol == b's' as u32 {
                                    new_flags.dotall = !negate;
                                    self.pos += 1;
                                } else if symbol == b'x' as u32 {
                                    new_flags.comments = !negate;
                                    self.pos += 1;
                                } else if symbol == b'u' as u32 {
                                    new_flags.unicode_case = !negate;
                                    self.pos += 1;
                                } else if symbol == b'U' as u32 {
                                    new_flags.unicode_class = !negate;
                                    if !negate {
                                        new_flags.unicode_case = true;
                                    }
                                    self.pos += 1;
                                } else if symbol == b'd' as u32 {
                                    new_flags.unix_lines = !negate;
                                    self.pos += 1;
                                } else if symbol == b':' as u32 || symbol == b')' as u32 {
                                    self.pos += 1;
                                    if symbol == b')' as u32 {
                                        self.flags = new_flags;
                                        return Ok(Node::Empty);
                                    }
                                    let saved = self.flags;
                                    self.flags = new_flags;
                                    let node = self.parse_alt()?;
                                    self.flags = saved;
                                    if self.next() != Some(b')' as u32) {
                                        return Err(());
                                    }
                                    return Ok(Node::Group {
                                        index: None,
                                        node: Box::new(node),
                                    });
                                } else {
                                    return Err(());
                                }
                            }
                        }
                        _ => return Err(()),
                    }
                } else {
                    self.groups += 1;
                    if self.groups > MAX_GROUPS {
                        return Err(());
                    }
                    let index = self.groups;
                    let saved = self.flags;
                    let node = self.parse_alt()?;
                    self.flags = saved;
                    if self.next() != Some(b')' as u32) {
                        return Err(());
                    }
                    Ok(Node::Group {
                        index: Some(index),
                        node: Box::new(node),
                    })
                }
            }
            b'[' if cp == b'[' as u32 => self.parse_class(),
            b'.' if cp == b'.' as u32 => Ok(Node::Any {
                dotall: self.flags.dotall,
                unix_lines: self.flags.unix_lines,
            }),
            b'^' if cp == b'^' as u32 => Ok(Node::Start {
                multiline: self.flags.multiline,
                unix_lines: self.flags.unix_lines,
            }),
            b'$' if cp == b'$' as u32 => Ok(Node::End {
                multiline: self.flags.multiline,
                unix_lines: self.flags.unix_lines,
            }),
            b'\\' if cp == b'\\' as u32 => self.parse_atom_escape(),
            b'*' if cp == b'*' as u32 => Err(()),
            b'+' if cp == b'+' as u32 => Err(()),
            b'?' if cp == b'?' as u32 => Err(()),
            b'{' if cp == b'{' as u32 => Err(()),
            b')' if cp == b')' as u32 => Err(()),
            _ => Ok(Node::Literal {
                cp,
                insensitive: self.flags.insensitive,
                unicode_case: self.flags.unicode_case,
            }),
        }
    }

    fn escape_cp(&mut self, cp: u32) -> Result<u32, ()> {
        match cp {
            0x74 => Ok(0x09),
            0x6e => Ok(0x0a),
            0x72 => Ok(0x0d),
            0x66 => Ok(0x0c),
            0x65 => Ok(0x1b),
            0x61 => Ok(0x07),
            0x78 => {
                let mut value = 0u32;
                for _ in 0..2 {
                    let digit = self.next().ok_or(())?;
                    let nibble = match digit {
                        0x30..=0x39 => digit - 0x30,
                        0x61..=0x66 => digit - 0x61 + 10,
                        0x41..=0x46 => digit - 0x41 + 10,
                        _ => return Err(()),
                    };
                    value = value * 16 + nibble;
                }
                Ok(value)
            }
            0x30..=0x39 => Err(()),
            0x41..=0x5a | 0x61..=0x7a => Err(()),
            _ => Ok(cp),
        }
    }

    fn parse_atom_escape(&mut self) -> Result<Node, ()> {
        let cp = self.next().ok_or(())?;
        let insensitive = self.flags.insensitive;
        let unicode_case = self.flags.unicode_case;
        let unicode_class = self.flags.unicode_class;
        match cp {
            0x64 => Ok(Node::Class {
                negated: false,
                items: vec![ClassItem::Digit {
                    negate: false,
                    unicode: unicode_class,
                }],
                insensitive,
                unicode_case,
            }),
            0x44 => Ok(Node::Class {
                negated: false,
                items: vec![ClassItem::Digit {
                    negate: true,
                    unicode: unicode_class,
                }],
                insensitive,
                unicode_case,
            }),
            0x77 => Ok(Node::Class {
                negated: false,
                items: vec![ClassItem::Word {
                    negate: false,
                    unicode: unicode_class,
                }],
                insensitive,
                unicode_case,
            }),
            0x57 => Ok(Node::Class {
                negated: false,
                items: vec![ClassItem::Word {
                    negate: true,
                    unicode: unicode_class,
                }],
                insensitive,
                unicode_case,
            }),
            0x73 => Ok(Node::Class {
                negated: false,
                items: vec![ClassItem::Space {
                    negate: false,
                    unicode: unicode_class,
                }],
                insensitive,
                unicode_case,
            }),
            0x53 => Ok(Node::Class {
                negated: false,
                items: vec![ClassItem::Space {
                    negate: true,
                    unicode: unicode_class,
                }],
                insensitive,
                unicode_case,
            }),
            0x62 => Ok(Node::Boundary {
                want: true,
                unicode_class,
            }),
            0x42 => Ok(Node::Boundary {
                want: false,
                unicode_class,
            }),
            0x41 => Ok(Node::BeginInput),
            0x7a => Ok(Node::EndInput),
            0x5a => Ok(Node::EndInputFinalTerminator {
                unix_lines: self.flags.unix_lines,
            }),
            0x31..=0x39 => {
                let mut group = (cp - b'0' as u32) as usize;
                while let Some(next) = self.peek() {
                    if !is_digit(next) {
                        break;
                    }
                    group = group
                        .saturating_mul(10)
                        .saturating_add((next - b'0' as u32) as usize);
                    if group > MAX_GROUPS {
                        return Err(());
                    }
                    self.pos += 1;
                }
                Ok(Node::Backref { group, insensitive, unicode_case })
            }
            0x6b => {
                if self.next() != Some(b'<' as u32) {
                    return Err(());
                }
                let mut name = Vec::new();
                while let Some(glyph) = self.peek() {
                    if glyph == b'>' as u32 {
                        break;
                    }
                    name.push(glyph);
                    self.pos += 1;
                }
                if name.is_empty() || self.next() != Some(b'>' as u32) {
                    return Err(());
                }
                let group = self
                    .names
                    .iter()
                    .find(|(existing, _)| *existing == name)
                    .map(|(_, index)| *index)
                    .ok_or(())?;
                Ok(Node::Backref { group, insensitive, unicode_case })
            }
            _ => Ok(Node::Literal {
                cp: self.escape_cp(cp)?,
                insensitive,
                unicode_case,
            }),
        }
    }

    fn parse_class_atom(&mut self) -> Result<ClassAtom, ()> {
        let cp = self.next().ok_or(())?;
        if cp != b'\\' as u32 {
            return Ok(ClassAtom::Cp(cp));
        }
        let escaped = self.next().ok_or(())?;
        let unicode = self.flags.unicode_class;
        match escaped {
            0x64 => Ok(ClassAtom::Item(ClassItem::Digit {
                negate: false,
                unicode,
            })),
            0x44 => Ok(ClassAtom::Item(ClassItem::Digit {
                negate: true,
                unicode,
            })),
            0x77 => Ok(ClassAtom::Item(ClassItem::Word {
                negate: false,
                unicode,
            })),
            0x57 => Ok(ClassAtom::Item(ClassItem::Word {
                negate: true,
                unicode,
            })),
            0x73 => Ok(ClassAtom::Item(ClassItem::Space {
                negate: false,
                unicode,
            })),
            0x53 => Ok(ClassAtom::Item(ClassItem::Space {
                negate: true,
                unicode,
            })),
            0x62 => Ok(ClassAtom::Cp(0x08)),
            _ => Ok(ClassAtom::Cp(self.escape_cp(escaped)?)),
        }
    }

    fn parse_class(&mut self) -> Result<Node, ()> {
        let negated = if self.peek() == Some(b'^' as u32) {
            self.pos += 1;
            true
        } else {
            false
        };
        let mut items = Vec::new();
        let mut first = true;
        loop {
            self.skip_ignorable();
            let cp = self.peek().ok_or(())?;
            if cp == b']' as u32 && !first {
                self.pos += 1;
                break;
            }
            first = false;
            match self.parse_class_atom()? {
                ClassAtom::Item(item) => items.push(item),
                ClassAtom::Cp(start) => {
                    self.skip_ignorable();
                    let is_range = if self.peek() == Some(b'-' as u32) {
                        let mut probe = self.pos + 1;
                        if self.flags.comments {
                            loop {
                                match self.cps.get(probe).copied() {
                                    Some(chunk) if is_space(chunk) => probe += 1,
                                    Some(chunk) if chunk == b'#' as u32 => {
                                        probe += 1;
                                        while let Some(unit) = self.cps.get(probe).copied() {
                                            probe += 1;
                                            if is_line_terminator(unit, self.flags.unix_lines) {
                                                break;
                                            }
                                        }
                                    }
                                    _ => break,
                                }
                            }
                        }
                        self.cps
                            .get(probe)
                            .copied()
                            .map_or(false, |end| end != b']' as u32)
                    } else {
                        false
                    };
                    if is_range {
                        self.pos += 1;
                        self.skip_ignorable();
                        let end = match self.parse_class_atom()? {
                            ClassAtom::Cp(end) => end,
                            ClassAtom::Item(_) => return Err(()),
                        };
                        if end < start {
                            return Err(());
                        }
                        items.push(ClassItem::Range(start, end));
                    } else if self.peek() == Some(b'-' as u32) {
                        self.pos += 1;
                        items.push(ClassItem::Range(start, start));
                        items.push(ClassItem::Range(b'-' as u32, b'-' as u32));
                    } else {
                        items.push(ClassItem::Range(start, start));
                    }
                }
            }
        }
        Ok(Node::Class {
            negated,
            items,
            insensitive: self.flags.insensitive,
            unicode_case: self.flags.unicode_case,
        })
    }
}

fn class_matches(
    items: &[ClassItem],
    negated: bool,
    cp: u32,
    insensitive: bool,
    unicode_case: bool,
) -> bool {
    let matches_candidate = |candidate: u32| {
        items.iter().any(|item| match *item {
            ClassItem::Range(start, end) => candidate >= start && candidate <= end,
            ClassItem::Digit { negate, unicode } => is_digit_class(cp, unicode) != negate,
            ClassItem::Word { negate, unicode } => is_word_class(cp, unicode) != negate,
            ClassItem::Space { negate, unicode } => is_space_class(cp, unicode) != negate,
        })
    };
    let mut found = matches_candidate(cp);
    if !found && insensitive {
        if unicode_case {
            found = matches_candidate(case_fold(cp))
                || matches_candidate(simple_upper(cp))
                || matches_candidate(simple_lower(cp));
        } else {
            found = matches_candidate(ascii_lower(cp))
                || matches_candidate(ascii_upper(cp));
        }
    }
    found != negated
}

#[derive(Clone)]
struct State {
    pos: usize,
    caps: Vec<Option<(usize, usize)>>,
}

struct Matcher<'a> {
    input: &'a [u16],
    steps: usize,
}

impl<'a> Matcher<'a> {
    fn step(&mut self) -> Result<(), ()> {
        self.steps += 1;
        if self.steps > MAX_STEPS {
            Err(())
        } else {
            Ok(())
        }
    }

    fn line_start(&self, pos: usize, unix_lines: bool) -> bool {
        if pos == 0 {
            return true;
        }
        let prev = self.input[pos - 1] as u32;
        if !unix_lines
            && prev == b'\r' as u32
            && pos < self.input.len()
            && self.input[pos] == b'\n' as u16
        {
            return false;
        }
        is_line_terminator(prev, unix_lines)
    }

    fn line_end(&self, pos: usize, unix_lines: bool) -> bool {
        if pos >= self.input.len() {
            return true;
        }
        let cp = self.input[pos] as u32;
        if !unix_lines && cp == b'\n' as u32 && pos > 0 && self.input[pos - 1] == b'\r' as u16 {
            return false;
        }
        is_line_terminator(cp, unix_lines)
    }

    fn at_end(&self, pos: usize, unix_lines: bool) -> bool {
        let len = self.input.len();
        if pos == len {
            return true;
        }
        if pos + 1 == len {
            let last = self.input[pos] as u32;
            if is_line_terminator(last, unix_lines) {
                return true;
            }
        }
        if !unix_lines
            && pos + 2 == len
            && self.input[pos] == b'\r' as u16
            && self.input[pos + 1] == b'\n' as u16
        {
            return true;
        }
        false
    }

    fn match_node(&mut self, node: &Node, state: State) -> Result<Vec<State>, ()> {
        self.step()?;
        match node {
            Node::Empty => Ok(vec![state]),
            Node::Literal {
                cp: expected,
                insensitive,
                unicode_case,
            } => match next_cp(self.input, state.pos) {
                Some((cp, length))
                    if literal_matches(*expected, cp, *insensitive, *unicode_case) =>
                {
                    Ok(vec![State {
                        pos: state.pos + length,
                        caps: state.caps,
                    }])
                }
                _ => Ok(Vec::new()),
            },
            Node::Any { dotall, unix_lines } => match next_cp(self.input, state.pos) {
                Some((cp, length))
                    if *dotall || !is_line_terminator(cp, *unix_lines) =>
                {
                    Ok(vec![State {
                        pos: state.pos + length,
                        caps: state.caps,
                    }])
                }
                _ => Ok(Vec::new()),
            },
            Node::Start {
                multiline,
                unix_lines,
            } => {
                let matched = if *multiline {
                    self.line_start(state.pos, *unix_lines)
                } else {
                    state.pos == 0
                };
                if matched {
                    Ok(vec![state])
                } else {
                    Ok(Vec::new())
                }
            }
            Node::End {
                multiline,
                unix_lines,
            } => {
                let matched = if *multiline {
                    self.line_end(state.pos, *unix_lines)
                } else {
                    self.at_end(state.pos, *unix_lines)
                };
                if matched {
                    Ok(vec![state])
                } else {
                    Ok(Vec::new())
                }
            }
            Node::BeginInput => {
                if state.pos == 0 {
                    Ok(vec![state])
                } else {
                    Ok(Vec::new())
                }
            }
            Node::EndInput => {
                if state.pos == self.input.len() {
                    Ok(vec![state])
                } else {
                    Ok(Vec::new())
                }
            }
            Node::EndInputFinalTerminator { unix_lines } => {
                if self.at_end(state.pos, *unix_lines) {
                    Ok(vec![state])
                } else {
                    Ok(Vec::new())
                }
            }
            Node::Boundary {
                want,
                unicode_class,
            } => {
                let before = prev_cp(self.input, state.pos)
                    .map(|cp| is_word_class(cp, *unicode_class))
                    .unwrap_or(false);
                let after = next_cp(self.input, state.pos)
                    .map(|(cp, _)| is_word_class(cp, *unicode_class))
                    .unwrap_or(false);
                let is_boundary = before != after;
                if is_boundary == *want {
                    Ok(vec![state])
                } else {
                    Ok(Vec::new())
                }
            }
            Node::Class {
                negated,
                items,
                insensitive,
                unicode_case,
            } => match next_cp(self.input, state.pos) {
                Some((cp, length))
                    if class_matches(
                        items,
                        *negated,
                        cp,
                        *insensitive,
                        *unicode_case,
                    ) =>
                {
                    Ok(vec![State {
                        pos: state.pos + length,
                        caps: state.caps,
                    }])
                }
                _ => Ok(Vec::new()),
            },
            Node::Group { index, node: inner } => {
                let start = state.pos;
                let results = self.match_node(inner, state)?;
                let mut out = Vec::with_capacity(results.len());
                for mut result in results {
                    if let Some(group) = index {
                        if *group >= 1 && *group <= result.caps.len() {
                            result.caps[*group - 1] = Some((start, result.pos));
                        }
                    }
                    out.push(result);
                }
                Ok(out)
            }
            Node::Concat(children) => {
                let mut states = vec![state];
                for child in children {
                    let mut next = Vec::new();
                    for item in states {
                        next.extend(self.match_node(child, item)?);
                    }
                    states = next;
                    if states.is_empty() {
                        break;
                    }
                }
                Ok(states)
            }
            Node::Alt(branches) => {
                let mut out = Vec::new();
                for branch in branches {
                    out.extend(self.match_node(branch, state.clone())?);
                }
                Ok(out)
            }
            Node::Repeat {
                node: inner,
                min,
                max,
                greedy,
            } => self.match_repeat(inner, *min, *max, *greedy, state),
            Node::Look {
                ahead,
                positive,
                node: inner,
                width,
            } => {
                if *ahead {
                    let results = self.match_node(inner, state.clone())?;
                    if *positive {
                        if let Some(mut first) = results.into_iter().next() {
                            first.pos = state.pos;
                            Ok(vec![first])
                        } else {
                            Ok(Vec::new())
                        }
                    } else if results.is_empty() {
                        Ok(vec![state])
                    } else {
                        Ok(Vec::new())
                    }
                } else {
                    if state.pos < *width {
                        return Ok(if *positive { Vec::new() } else { vec![state] });
                    }
                    let mut probe = state.clone();
                    probe.pos = state.pos - *width;
                    let results = self.match_node(inner, probe)?;
                    if *positive {
                        if let Some(first) = results
                            .into_iter()
                            .find(|result| result.pos == state.pos)
                        {
                            Ok(vec![first])
                        } else {
                            Ok(Vec::new())
                        }
                    } else if results
                        .iter()
                        .any(|result| result.pos == state.pos)
                    {
                        Ok(Vec::new())
                    } else {
                        Ok(vec![state])
                    }
                }
            }
            Node::Backref {
                group,
                insensitive,
                unicode_case,
            } => {
                let range = state.caps.get(*group - 1).copied().flatten();
                match range {
                    Some((start, end)) if start <= end && end <= self.input.len() => {
                        let expected = &self.input[start..end];
                        let pos = state.pos;
                        let same = if pos + expected.len() <= self.input.len() {
                            let candidate = &self.input[pos..pos + expected.len()];
                            if *insensitive && *unicode_case {
                                let left = decode_units(candidate);
                                let right = decode_units(expected);
                                left.len() == right.len()
                                    && left.iter().zip(right.iter()).all(|(a, b)| {
                                        literal_matches(*b, *a, true, true)
                                    })
                            } else if *insensitive {
                                candidate.iter().zip(expected.iter()).all(|(a, b)| {
                                    let left = *a as u32;
                                    let right = *b as u32;
                                    left == right || ascii_lower(left) == ascii_lower(right)
                                })
                            } else {
                                candidate == expected
                            }
                        } else {
                            false
                        };
                        if same {
                            let mut next = state;
                            next.pos = pos + expected.len();
                            Ok(vec![next])
                        } else {
                            Ok(Vec::new())
                        }
                    }
                    _ => Ok(Vec::new()),
                }
            }
        }
    }

    fn match_repeat(
        &mut self,
        node: &Node,
        min: usize,
        max: Option<usize>,
        greedy: bool,
        state: State,
    ) -> Result<Vec<State>, ()> {
        let mut levels: Vec<Vec<State>> = vec![vec![state]];
        loop {
            let count = levels.len() - 1;
            if let Some(limit) = max {
                if count >= limit {
                    break;
                }
            }
            let previous = levels.last().cloned().unwrap_or_default();
            let mut next = Vec::new();
            let mut progress = false;
            for item in previous {
                let start_pos = item.pos;
                for result in self.match_node(node, item)? {
                    if result.pos != start_pos {
                        progress = true;
                    }
                    next.push(result);
                }
            }
            if next.is_empty() {
                break;
            }
            levels.push(next);
            if !progress {
                let current = levels.len() - 1;
                if current < min {
                    let last = levels.last().cloned().unwrap_or_default();
                    for _ in current..min {
                        levels.push(last.clone());
                    }
                }
                break;
            }
        }
        let max_count = levels.len() - 1;
        let mut out = Vec::new();
        if greedy {
            let mut count = max_count;
            loop {
                if count >= min && max.map(|limit| count <= limit).unwrap_or(true) {
                    out.extend(levels[count].iter().cloned());
                }
                if count == 0 {
                    break;
                }
                count -= 1;
            }
        } else {
            for count in min..=max_count {
                if max.map(|limit| count <= limit).unwrap_or(true) {
                    out.extend(levels[count].iter().cloned());
                }
            }
        }
        Ok(out)
    }
}

fn fixed_width(node: &Node) -> Result<usize, ()> {
    match node {
        Node::Empty
        | Node::Start { .. }
        | Node::End { .. }
        | Node::BeginInput
        | Node::EndInput
        | Node::EndInputFinalTerminator { .. }
        | Node::Boundary { .. } => Ok(0),
        Node::Literal { cp, .. } => Ok(if *cp > 0xFFFF { 2 } else { 1 }),
        Node::Class { items, .. } => {
            if items.iter().all(|item| match *item {
                ClassItem::Range(_, end) => end <= 0xFFFF,
                ClassItem::Digit { .. } | ClassItem::Word { .. } | ClassItem::Space { .. } => true,
            }) {
                Ok(1)
            } else {
                Err(())
            }
        }
        Node::Group { node: inner, .. } => fixed_width(inner),
        Node::Look { .. } => Ok(0),
        Node::Concat(children) => {
            let mut total = 0usize;
            for child in children {
                total = total.checked_add(fixed_width(child)?).ok_or(())?;
            }
            Ok(total)
        }
        Node::Alt(branches) => {
            let mut width = None;
            for branch in branches {
                let next = fixed_width(branch)?;
                match width {
                    None => width = Some(next),
                    Some(existing) if existing == next => {}
                    Some(_) => return Err(()),
                }
            }
            width.ok_or(())
        }
        Node::Repeat {
            node: inner,
            min,
            max,
            ..
        } => {
            if Some(*min) != *max {
                return Err(());
            }
            fixed_width(inner)?.checked_mul(*min).ok_or(())
        }
        Node::Any { .. } | Node::Backref { .. } => Err(()),
    }
}

fn validate_refs(node: &Node, groups: usize) -> Result<(), ()> {
    match node {
        Node::Backref { group, .. } => {
            if *group == 0 || *group > groups {
                Err(())
            } else {
                Ok(())
            }
        }
        Node::Group { node: inner, .. } | Node::Look { node: inner, .. } => {
            validate_refs(inner, groups)
        }
        Node::Repeat { node: inner, .. } => validate_refs(inner, groups),
        Node::Concat(children) | Node::Alt(children) => {
            for child in children {
                validate_refs(child, groups)?;
            }
            Ok(())
        }
        _ => Ok(()),
    }
}

/// Compile a pattern from UTF-16 code units.
pub fn compile(pattern: &[u16]) -> Result<Regex, ()> {
    let cps = decode_units(pattern);
    let mut parser = Parser {
        cps,
        pos: 0,
        groups: 0,
        names: Vec::new(),
        flags: Flags::NONE,
    };
    let root = parser.parse_alt()?;
    if parser.pos != parser.cps.len() {
        return Err(());
    }
    validate_refs(&root, parser.groups)?;
    Ok(Regex {
        root,
        groups: parser.groups,
        names: parser.names,
    })
}

impl Regex {
    /// Group number for a named capturing group, if the pattern defines it.
    pub fn group_index(&self, name: &[u16]) -> Option<usize> {
        let cps = decode_units(name);
        self.names
            .iter()
            .find(|(existing, _)| *existing == cps)
            .map(|(_, index)| *index)
    }

    /// True when the whole input matches the pattern, as `String.matches`.
    pub fn is_full_match(&self, input: &[u16]) -> Result<bool, ()> {
        let mut matcher = Matcher { input, steps: 0 };
        let caps = vec![None; self.groups];
        let states = matcher.match_node(&self.root, State { pos: 0, caps })?;
        Ok(states.iter().any(|state| state.pos == input.len()))
    }

    /// Leftmost match at or after `from`, with Java's greedy preference order.
    pub fn find_from(&self, input: &[u16], from: usize) -> Result<Option<Match>, ()> {
        if from > input.len() {
            return Ok(None);
        }
        let mut start = from;
        loop {
            let mut matcher = Matcher { input, steps: 0 };
            let caps = vec![None; self.groups];
            let states = matcher.match_node(&self.root, State { pos: start, caps })?;
            if let Some(state) = states.into_iter().next() {
                return Ok(Some(Match {
                    start,
                    end: state.pos,
                    groups: state.caps,
                }));
            }
            if start >= input.len() {
                return Ok(None);
            }
            let step = next_cp(input, start).map(|(_, length)| length).unwrap_or(1);
            start += step;
        }
    }
}

/// Expand a Java replacement string for one match: `$n` group references and
/// backslash escapes. Unsupported or invalid references return `Err(())`.
pub fn expand_replacement(
    input: &[u16],
    matched: &Match,
    replacement: &[u16],
    regex: &Regex,
) -> Result<Vec<u16>, ()> {
    let mut out = Vec::new();
    let mut index = 0usize;
    while index < replacement.len() {
        let unit = replacement[index];
        if unit == b'$' as u16 {
            index += 1;
            let first = *replacement.get(index).ok_or(())?;
            let group = if first == b'{' as u16 {
                index += 1;
                let start = index;
                while index < replacement.len() && replacement[index] != b'}' as u16 {
                    index += 1;
                }
                if index >= replacement.len() {
                    return Err(());
                }
                let name = &replacement[start..index];
                index += 1;
                regex.group_index(name).ok_or(())?
            } else {
                if !(b'0' as u16..=b'9' as u16).contains(&first) {
                    return Err(());
                }
                let mut group = (first - b'0' as u16) as usize;
                index += 1;
                if group > matched.groups.len() {
                    return Err(());
                }
                while index < replacement.len() {
                    let next = replacement[index];
                    if !(b'0' as u16..=b'9' as u16).contains(&next) {
                        break;
                    }
                    let candidate = group * 10 + (next - b'0' as u16) as usize;
                    if candidate > matched.groups.len() {
                        break;
                    }
                    group = candidate;
                    index += 1;
                }
                group
            };
            let range = if group == 0 {
                Some((matched.start, matched.end))
            } else {
                matched.groups.get(group - 1).copied().flatten()
            };
            if let Some((start, end)) = range {
                out.extend_from_slice(&input[start..end]);
            }
        } else if unit == b'\\' as u16 {
            index += 1;
            let escaped = *replacement.get(index).ok_or(())?;
            out.push(escaped);
            index += 1;
        } else {
            out.push(unit);
            index += 1;
        }
    }
    Ok(out)
}

/// Replace every match, or only the first when `all` is false.
pub fn replace(
    input: &[u16],
    regex: &Regex,
    replacement: &[u16],
    all: bool,
) -> Result<Vec<u16>, ()> {
    let mut out = Vec::new();
    let mut search = 0usize;
    let mut last_end = 0usize;
    loop {
        let matched = match regex.find_from(input, search)? {
            Some(value) => value,
            None => break,
        };
        if matched.start < last_end {
            break;
        }
        out.extend_from_slice(&input[last_end..matched.start]);
        out.extend_from_slice(&expand_replacement(input, &matched, replacement, regex)?);
        last_end = matched.end;
        if !all {
            break;
        }
        if matched.end == matched.start {
            if matched.end >= input.len() {
                break;
            }
            let step = next_cp(input, matched.end)
                .map(|(_, length)| length)
                .unwrap_or(1);
            search = matched.end + step;
        } else {
            search = matched.end;
        }
    }
    out.extend_from_slice(&input[last_end..]);
    Ok(out)
}

/// Java `String.split(regex, limit)` over UTF-16 code units.
pub fn split(input: &[u16], regex: &Regex, limit: i32) -> Result<Vec<Vec<u16>>, ()> {
    if input.is_empty() {
        return Ok(vec![Vec::new()]);
    }
    let limited = limit > 0;
    let mut pieces: Vec<Vec<u16>> = Vec::new();
    let mut index = 0usize;
    let mut search = 0usize;
    loop {
        let matched = match regex.find_from(input, search)? {
            Some(value) => value,
            None => break,
        };
        if limited && pieces.len() as i32 >= limit - 1 {
            pieces.push(input[index..].to_vec());
            index = input.len();
            break;
        }
        if index == 0 && matched.start == 0 && matched.end == 0 {
            if matched.end >= input.len() {
                break;
            }
            let step = next_cp(input, matched.end)
                .map(|(_, length)| length)
                .unwrap_or(1);
            search = matched.end + step;
            continue;
        }
        pieces.push(input[index..matched.start].to_vec());
        index = matched.end;
        if matched.end == matched.start {
            if matched.end >= input.len() {
                search = input.len() + 1;
                continue;
            }
            let step = next_cp(input, matched.end)
                .map(|(_, length)| length)
                .unwrap_or(1);
            search = matched.end + step;
        } else {
            search = matched.end;
        }
    }
    if index == 0 {
        return Ok(vec![input.to_vec()]);
    }
    if !limited || (pieces.len() as i32) < limit {
        pieces.push(input[index..].to_vec());
    }
    if limit == 0 {
        while pieces.last().map(|piece| piece.is_empty()).unwrap_or(false) {
            pieces.pop();
        }
    }
    Ok(pieces)
}
