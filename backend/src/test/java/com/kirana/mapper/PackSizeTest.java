package com.kirana.mapper;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

class PackSizeTest {

    @Test
    void gramsAndMillilitresArePricedPerKgOrLitre() {
        assertThat(PackSize.unitPrice("Assam Tea (500 g)", 260)).isEqualTo(520.0);
        assertThat(PackSize.unitPrice("Coriander Leaves (100 g)", 15)).isEqualTo(150.0);
        assertThat(PackSize.unitPrice("Amul Taaza Milk (500 ml)", 27)).isEqualTo(54.0);
        assertThat(PackSize.unitPrice("Dummy Tea 250g", 50)).isEqualTo(200.0);
    }

    @Test
    void kilosAndLitresArePricedPerUnit() {
        assertThat(PackSize.unitPrice("Basmati Rice (5 kg)", 600)).isEqualTo(120.0);
        assertThat(PackSize.unitPrice("Sunflower Oil (1 L)", 160)).isEqualTo(160.0);
        assertThat(PackSize.unitPrice("Papaya (1 pc, ~1 kg)", 60)).isEqualTo(60.0);
    }

    @Test
    void namesWithoutAWeightOrVolumeHaveNoUnitPrice() {
        assertThat(PackSize.unitPrice("Bananas (Robusta, 1 dozen)", 60)).isNull();
        assertThat(PackSize.unitPrice("Eggs (6 pcs)", 48)).isNull();
        assertThat(PackSize.unitPrice(null, 10)).isNull();
    }
}
