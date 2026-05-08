/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements. See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership. The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License. You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing,
 * software distributed under the License is distributed on an
 * "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
 * KIND, either express or implied. See the License for the
 * specific language governing permissions and limitations
 * under the License.
 */
package org.apache.fineract.integrationtests;

import java.math.BigDecimal;
import java.util.List;
import lombok.extern.slf4j.Slf4j;
import org.apache.fineract.client.models.GetLoansLoanIdRepaymentPeriod;
import org.apache.fineract.client.models.GetLoansLoanIdResponse;
import org.apache.fineract.client.models.PostLoanProductsResponse;
import org.apache.fineract.client.models.PostLoansResponse;
import org.apache.fineract.integrationtests.common.ClientHelper;
import org.apache.fineract.integrationtests.common.Utils;
import org.apache.fineract.integrationtests.common.charges.ChargesHelper;
import org.junit.jupiter.api.Assertions;
import org.junit.jupiter.api.Test;

/**
 * Integration tests for disbursement charges on progressive loans (FINERACT-2520).
 * <p>
 * Verifies that disbursement charges are correctly calculated and appear in the disbursement period of the repayment
 * schedule, and are not incorrectly added to regular installment periods.
 */
@Slf4j
public class ProgressiveLoanDisbursementChargeTest extends BaseLoanIntegrationTest {

    /**
     * Verifies that a flat disbursement charge (EUR 10.00) is correctly applied to a progressive loan: charge appears
     * in the loan summary totals, is shown in the disbursement period row, and does not appear in any installment
     * period.
     */
    @Test
    public void testFlatDisbursementChargeOnProgressiveLoan() {
        runAt("01 January 2024", () -> {
            final Integer chargeId = ChargesHelper.createCharges(requestSpec, responseSpec,
                    buildEurDisbursementChargeJson("10", ChargesHelper.CHARGE_CALCULATION_TYPE_FLAT));
            Assertions.assertNotNull(chargeId);

            final Long clientId = clientHelper.createClient(ClientHelper.defaultClientCreationRequest()).getClientId();
            final PostLoanProductsResponse productResponse = loanProductHelper.createLoanProduct(create4IProgressive());
            final Long productId = productResponse.getResourceId();

            final PostLoansResponse loanApplication = loanTransactionHelper
                    .applyLoan(applyLP2ProgressiveLoanRequest(clientId, productId, "01 January 2024", 100.0, 10.0, 4, null));
            final Long loanId = loanApplication.getLoanId();
            Assertions.assertNotNull(loanId);

            this.loanTransactionHelper.addChargesForLoan(loanId.intValue(),
                    String.format("{\"chargeId\": %d, \"locale\": \"en\", \"dateFormat\": \"dd MMMM yyyy\"}", chargeId));

            loanTransactionHelper.approveLoan(loanId, approveLoanRequest(100.0, "01 January 2024"));
            disburseLoan(loanId, BigDecimal.valueOf(100.0), "01 January 2024");

            final GetLoansLoanIdResponse loanDetails = loanTransactionHelper.getLoanDetails(loanId);
            Assertions.assertNotNull(loanDetails.getSummary());

            Assertions.assertEquals(10.0, Utils.getDoubleValue(loanDetails.getSummary().getFeeChargesCharged()), 0.01,
                    "Disbursement fee should be EUR 10.00 in total fee charges charged");
            Assertions.assertEquals(10.0, Utils.getDoubleValue(loanDetails.getSummary().getFeeChargesOutstanding()), 0.01,
                    "Disbursement fee should remain outstanding before repayment");

            final List<GetLoansLoanIdRepaymentPeriod> periods = loanDetails.getRepaymentSchedule().getPeriods();
            Assertions.assertFalse(periods.isEmpty());

            final GetLoansLoanIdRepaymentPeriod disbursementPeriod = periods.stream().filter(p -> p.getPeriod() == null).findFirst()
                    .orElse(null);
            if (disbursementPeriod != null) {
                Assertions.assertEquals(10.0, Utils.getDoubleValue(disbursementPeriod.getFeeChargesDue()), 0.01,
                        "Disbursement period should show EUR 10.00 fee in the repayment schedule");
            }

            periods.stream().filter(p -> p.getPeriod() != null && p.getPeriod() >= 1 && p.getPeriod() <= 4).forEach(p -> {
                Assertions.assertEquals(0.0, Utils.getDoubleValue(p.getFeeChargesDue()), 0.01,
                        "Installment period " + p.getPeriod() + " should not include the disbursement fee");
            });
        });
    }

    /**
     * Verifies that a percentage-based disbursement charge (10% of principal) is correctly applied to a progressive
     * loan: 10% of EUR 200 principal = EUR 20.00 charged, and no fee appears in installment periods.
     */
    @Test
    public void testPercentageDisbursementChargeOnProgressiveLoan() {
        runAt("01 June 2024", () -> {
            final Long chargeId = createDisbursementPercentageCharge(10.0);
            Assertions.assertNotNull(chargeId);

            final Long clientId = clientHelper.createClient(ClientHelper.defaultClientCreationRequest()).getClientId();
            final PostLoanProductsResponse productResponse = loanProductHelper.createLoanProduct(create4IProgressive());
            final Long productId = productResponse.getResourceId();

            final PostLoansResponse loanApp = loanTransactionHelper
                    .applyLoan(applyLP2ProgressiveLoanRequest(clientId, productId, "01 June 2024", 200.0, 10.0, 4, null));
            final Long loanId = loanApp.getLoanId();

            this.loanTransactionHelper.addChargesForLoan(loanId.intValue(),
                    String.format("{\"chargeId\": %d, \"locale\": \"en\", \"dateFormat\": \"dd MMMM yyyy\"}", chargeId));

            loanTransactionHelper.approveLoan(loanId, approveLoanRequest(200.0, "01 June 2024"));
            disburseLoan(loanId, BigDecimal.valueOf(200.0), "01 June 2024");

            final GetLoansLoanIdResponse loanDetails = loanTransactionHelper.getLoanDetails(loanId);
            Assertions.assertNotNull(loanDetails.getSummary());

            Assertions.assertEquals(20.0, Utils.getDoubleValue(loanDetails.getSummary().getFeeChargesCharged()), 0.01,
                    "10% of EUR 200 disbursement fee should be EUR 20.00");

            loanDetails.getRepaymentSchedule().getPeriods().stream()
                    .filter(p -> p.getPeriod() != null && p.getPeriod() >= 1 && p.getPeriod() <= 4).forEach(p -> {
                        Assertions.assertEquals(0.0, Utils.getDoubleValue(p.getFeeChargesDue()), 0.01,
                                "Installment period " + p.getPeriod() + " should not include the disbursement fee");
                    });
        });
    }

    private String buildEurDisbursementChargeJson(String amount, Integer calculationType) {
        return String.format(
                "{\"active\": true, \"amount\": \"%s\", \"chargeAppliesTo\": 1, "
                        + "\"chargeCalculationType\": %d, \"chargePaymentMode\": 0, \"chargeTimeType\": 1, "
                        + "\"currencyCode\": \"EUR\", \"locale\": \"en\", \"monthDayFormat\": \"dd MMM\", "
                        + "\"name\": \"%s\"}",
                amount, calculationType, Utils.uniqueRandomStringGenerator("Disbursement_Fee_EUR_", 6));
    }
}
