package com.kirana.mapper;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Price per kg or per litre, read from the pack size in a product's name, so shoppers can compare
 * packs: "Assam Tea (500 g)" at 260 → 520.0 per kg; "Coriander Leaves (100 g)" at 15 → 150.0 per kg.
 * Names without a weight or volume ("Bananas (Robusta, 1 dozen)") have no unit price.
 */
final class PackSize {

    private static final Pattern SIZE = Pattern.compile("(\\d[\\d.]*)\\s*(kg|g|ml|l)\\b", Pattern.CASE_INSENSITIVE);

    private PackSize() {
    }

    /** Price per kg (for g/kg) or per litre (for ml/l), rounded to paise; null if the name has no size. */
    static Double unitPrice(String name, double price) {
        Matcher m = SIZE.matcher(name == null ? "" : name);
        if (!m.find()) {
            return null;
        }
        int amount = Integer.parseInt(m.group(1));
        if (amount == 0) {
            return null;
        }
        String unit = m.group(2).toLowerCase();
        double perUnit = unit.equals("g") || unit.equals("ml") ? price * 1000 / amount : price / amount;
        return Math.round(perUnit * 100) / 100.0;
    }
}
