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

import java.util.HashMap;
import org.apache.fineract.client.models.GetLoansLoanIdResponse;
import org.apache.fineract.client.models.PostClientsResponse;
import org.apache.fineract.client.models.PostLoanProductsResponse;
import org.apache.fineract.integrationtests.common.ClientHelper;
import org.apache.fineract.integrationtests.common.Utils;
import org.apache.fineract.integrationtests.common.charges.ChargesHelper;
import org.junit.jupiter.api.Assertions;
import org.junit.jupiter.api.Test;

public class ProgressiveLoanDisbursementChargeTest extends BaseLoanIntegrationTest {

    @Test
    public void testDisbursementChargeLifecycle() {
        runAt("1 January 2024", () -> {
            // 1. Create Disbursement Charge
            final HashMap<String, Object> chargeMap = new HashMap<>();
            chargeMap.put("name", Utils.uniqueRandomStringGenerator("Fee_", 6));
            chargeMap.put("amount", 10.0);
            chargeMap.put("currencyCode", "USD");
            chargeMap.put("chargeTimeType", 1);
            chargeMap.put("chargeAppliesTo", 1);
            chargeMap.put("chargeCalculationType", 1);
            chargeMap.put("chargePaymentMode", 0);
            chargeMap.put("penalty", false);
            chargeMap.put("active", true);
            chargeMap.put("locale", "en");
            chargeMap.put("monthDayFormat", "dd MMMM");
            final Integer chargeId = ChargesHelper.createCharges(requestSpec, responseSpec, Utils.convertToJson(chargeMap));

            // 2. Create Client
            final PostClientsResponse client = clientHelper.createClient(ClientHelper.defaultClientCreationRequest());
            final Integer clientId = client.getClientId().intValue();

            // 3. Create Product (Fixed: We get the ID from the helper response)
            final var productRequest = create4IProgressive();
            final PostLoanProductsResponse productResponse = this.loanTransactionHelper.createLoanProduct(productRequest);
            final Integer productId = productResponse.getResourceId().intValue();

            // 4. Apply for Loan with the Charge included
            final HashMap<String, Object> loanMap = new HashMap<>();
            loanMap.put("clientId", clientId);
            loanMap.put("productId", productId);
            loanMap.put("principal", 100.0);
            loanMap.put("loanTermFrequency", 6);
            loanMap.put("loanTermFrequencyType", 2);
            loanMap.put("numberOfRepayments", 6);
            loanMap.put("repaymentEvery", 1);
            loanMap.put("repaymentFrequencyType", 2);
            loanMap.put("interestRatePerPeriod", 7.0);
            loanMap.put("amortizationType", 1);
            loanMap.put("interestType", 0);
            loanMap.put("interestCalculationPeriodType", 1);
            loanMap.put("expectedDisbursementDate", "1 January 2024");
            loanMap.put("submittedOnDate", "1 January 2024");
            loanMap.put("loanType", "individual");
            loanMap.put("dateFormat", "dd MMMM yyyy");
            loanMap.put("locale", "en");

            HashMap<String, Object> charge = new HashMap<>();
            charge.put("chargeId", chargeId);
            loanMap.put("charges", new Object[] { charge });

            final Integer loanId = this.loanTransactionHelper.getLoanId(Utils.convertToJson(loanMap));

            // 5. Approve and Disburse (Fixed: Passed 4 arguments as required)
            this.loanTransactionHelper.approveLoan("1 January 2024", loanId);
            this.loanTransactionHelper.disburseLoan("1 January 2024", loanId, "100.0", "default");

            // 6. Verifications
            final GetLoansLoanIdResponse loanDetails = this.loanTransactionHelper.getLoan(requestSpec, responseSpec, loanId);
            Assertions.assertEquals(10.0, loanDetails.getSummary().getFeeChargesCharged().doubleValue(), "Fee mismatch!");

            // 7. Repayment
            final HashMap<String, Object> repaymentMap = new HashMap<>();
            repaymentMap.put("transactionDate", "01 February 2024");
            repaymentMap.put("transactionAmount", "27.25");
            repaymentMap.put("dateFormat", "dd MMMM yyyy");
            repaymentMap.put("locale", "en");

            Utils.performServerPost(requestSpec, responseSpec,
                    "/loans/" + loanId + "/transactions?command=repayment&tenantIdentifier=default", Utils.convertToJson(repaymentMap),
                    null);

            final GetLoansLoanIdResponse updatedDetails = this.loanTransactionHelper.getLoan(requestSpec, responseSpec, loanId);
            Assertions.assertEquals(0.0, updatedDetails.getSummary().getFeeChargesOutstanding().doubleValue(), "Fee should be paid!");
        });
    }
}
